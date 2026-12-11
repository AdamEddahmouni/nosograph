#!/usr/bin/env python
"""Run the GWAS x expression convergence experiment (discovery item 6, #78).

Question: for each curated disease, do GWAS-associated genes overlap its
curated expression-consensus genes more than a size-matched null, and which
genes are nominated by both independent axes?

Workflow (the trust layer in action):

1. Fetch GWAS Catalog associations per disease from REST API v2
   (``/v2/associations?efo_trait=<name>``), cached under ``src/data/``;
   ``--offline`` refuses the network.
2. Load the curated GEO expression consensus for the same diseases.
3. Pre-register the contract from the design, then compute the overlaps,
   permutation p-values and ranked targets, and append the outcome to the
   claims ledger.

Example::

    python scripts/run_gwas_expression.py --permutations 500
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import requests

from med_research.biomed.gwas_expression_convergence import (
    evaluate_convergence,
    load_expression_consensus,
)
from med_research.biomed.mechanism_map import curated_disease_ids
from med_research.biomed.research_contract import (
    Baseline,
    ClaimsLedger,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    artifact_ref,
    pre_register,
)
from med_research.diseases.base import Disease
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "gwas_expression"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"
GWAS_API = "https://www.ebi.ac.uk/gwas/rest/api/v2"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def registry_mondo_ids() -> dict[str, str]:
    """Map every registry slug to its MONDO CURIE (first one wins per slug)."""
    from med_research.diseases.scaffold import load_disease_registry

    mapping: dict[str, str] = {}
    for entry in load_disease_registry():
        slug = entry.get("id")
        if not slug:
            continue
        for field in ("mondo_id", "efo_id"):
            value = str(entry.get(field) or "").strip().upper().replace("_", ":")
            if value.startswith("MONDO:"):
                mapping.setdefault(str(slug), value)
                break
    return mapping


def _normalize_trait_id(raw: str) -> str:
    value = str(raw or "").strip().upper()
    if not value:
        return ""
    return value.replace("_", ":") if ":" not in value else value


def _get_with_retry(url: str, *, params: dict[str, Any], attempts: int = 3) -> requests.Response:
    """GET with backoff; the GWAS API occasionally times out on large pages."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = requests.get(
                url,
                params=params,
                timeout=120,
                headers={"User-Agent": "NosoGraph/0.2 (research; gwas-expression)"},
            )
            response.raise_for_status()
            return response
        except (requests.exceptions.RequestException, TimeoutError) as exc:
            last_error = exc
            time.sleep(2 * (attempt + 1))
    assert last_error is not None
    raise last_error


def fetch_gwas_associations(
    disease_id: str,
    disease_name: str,
    *,
    mondo_id: str | None,
    cache_dir: Path,
    offline: bool,
    page_size: int = 200,
    max_pages: int = 10,
) -> dict[str, Any]:
    """Return cached GWAS v2 associations for a disease, fetching when allowed."""
    cache_path = cache_dir / f"{disease_id}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    if offline:
        raise SystemExit(
            f"--offline requested but no cached GWAS associations for '{disease_id}' "
            f"at {cache_path}"
        )

    def _fetch(query: dict[str, str]) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        for page in range(max_pages):
            response = _get_with_retry(
                f"{GWAS_API}/associations",
                params={**query, "page": page, "size": page_size},
            )
            body = response.json()
            associations = (body.get("_embedded") or {}).get("associations") or []
            if not associations:
                break
            for association in associations:
                collected.append(
                    {
                        "accession_id": association.get("accession_id"),
                        "p_value": association.get("p_value"),
                        "mapped_genes": association.get("mapped_genes") or [],
                        "efo_ids": [
                            _normalize_trait_id(trait.get("efo_id"))
                            for trait in association.get("efo_traits") or []
                        ],
                        "reported_trait": association.get("reported_trait") or [],
                    }
                )
            total_pages = int((body.get("page") or {}).get("totalPages") or 0)
            if page + 1 >= total_pages:
                break
            time.sleep(0.2)
        return collected

    # The registry's MONDO term is not always the Catalog's annotation (e.g.
    # tuberculosis: registry MONDO:0005919, Catalog MONDO:0018076), so an empty
    # ontology query falls back to the exact trait name.
    queries: list[dict[str, str]] = []
    if mondo_id:
        queries.append({"efo_id": mondo_id.replace(":", "_")})
    queries.append({"efo_trait": disease_name})
    attempted: list[dict[str, str]] = []
    records: list[dict[str, Any]] = []
    for query in queries:
        attempted.append(query)
        records = _fetch(query)
        if records:
            break

    payload = {
        "disease_id": disease_id,
        "disease_name": disease_name,
        "mondo_id": mondo_id,
        "queries": attempted,
        "retrieved_at": iso_utc(),
        "records": records,
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return payload


def gwas_gene_scores(payload: dict[str, Any], mondo_id: str | None) -> dict[str, float]:
    """Collapse association records into ``{gene: best p-value}``.

    Records are restricted to the disease's own MONDO trait when the API
    returns a mixed trait set; if the restriction would empty the set, the
    unfiltered records are kept and the caller sees the full count.
    """
    records = payload.get("records") or []
    if mondo_id:
        filtered = [r for r in records if mondo_id in (r.get("efo_ids") or [])]
        if filtered:
            records = filtered
    scores: dict[str, float] = defaultdict(lambda: 1.0)
    for record in records:
        p_value = record.get("p_value")
        try:
            p = float(p_value)
        except (TypeError, ValueError):
            continue
        for gene in record.get("mapped_genes") or []:
            symbol = str(gene).strip().upper()
            if symbol:
                scores[symbol] = min(scores[symbol], p)
    return dict(scores)


def build_contract(
    *,
    diseases: list[str],
    permutations: int,
    seed: int,
    retrieved: dict[str, str],
) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    return HypothesisContract(
        title="GWAS-associated genes converge with expression-consensus genes",
        question=(
            "For each curated disease, do GWAS Catalog-associated genes overlap "
            "the curated GEO expression-consensus genes more than a size-matched "
            "permutation null, and which genes are nominated by both axes?"
        ),
        rationale=(
            "Genetic association and differential expression are independent "
            "evidence types. A convergent gene is better supported than either "
            "axis alone, but only if the overlap exceeds chance -- so the design "
            "fixes a permutation null and an overlap-ratio metric up front."
        ),
        data_sources=[
            "GWAS Catalog REST API v2 /v2/associations (cached under src/data/)",
            "curated GEO expression consensus (pipeline.gene_expression.geo)",
            "curated disease modules: " + ", ".join(diseases),
            *[f"{name} retrieved_at {stamp}" for name, stamp in sorted(retrieved.items())],
            f"permutations={permutations}; seed={seed}",
        ],
        predictions=[
            Prediction(
                statement="Mean overlap ratio vs the permutation expectation is at least 2.0",
                metric="mean_overlap_ratio",
                direction="at_least",
                threshold=2.0,
            ),
            Prediction(
                statement="At least half of the diseases have a permutation p-value <= 0.05",
                metric="fraction_significant",
                direction="at_least",
                threshold=0.5,
            ),
            Prediction(
                statement="At least five genes are nominated by both axes in total",
                metric="total_overlap",
                direction="at_least",
                threshold=5,
            ),
        ],
        baseline=Baseline(
            name="size-matched permutation",
            description=(
                "Expression-set size genes sampled from the observed two-axis gene "
                "universe, preserving the GWAS set."
            ),
        ),
        metrics=[
            MetricSpec(
                name="mean_overlap_ratio",
                definition="Mean over diseases of observed overlap / expected overlap.",
            ),
            MetricSpec(
                name="fraction_significant",
                definition="Fraction of diseases whose permutation p-value is <= 0.05.",
            ),
            MetricSpec(
                name="total_overlap",
                definition="Total number of genes present in both axes across diseases.",
            ),
        ],
        controls=Controls(
            positive="A disease with a large expression set must still beat its own size-matched null.",
            negative=(
                "Permutation null resamples the expression set from the two-axis gene "
                "universe while keeping the GWAS set fixed."
            ),
            confounders=[
                "the curated expression consensus is itself literature-curated",
                "GWAS associations are biased toward well-studied loci and large cohorts",
                "the two-axis universe is disease-biased and not the whole genome",
                "a GWAS gene may be the nearest gene rather than the causal one",
            ],
        ),
        analysis_plan=(
            "For each disease, keep GWAS associations annotated to its MONDO trait, "
            "collapse to {gene: best p}, intersect with the curated consensus genes, "
            "and compare the overlap to 500 permutations of the expression set. "
            "Rank convergent genes by -log10(best p) * expression confidence."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    diseases = curated_disease_ids()
    for extra in args.include:
        if extra not in diseases:
            diseases.append(extra)
    mondo_ids = registry_mondo_ids()
    expression = load_expression_consensus(diseases)
    # A disease without an expression consensus cannot be evaluated; the
    # registered contract must not claim more than the run can cover.
    diseases = [disease_id for disease_id in diseases if expression.get(disease_id)]

    payloads: dict[str, dict[str, Any]] = {}
    for disease_id in diseases:
        payloads[disease_id] = fetch_gwas_associations(
            disease_id,
            Disease(disease_id).profile.name,
            mondo_id=mondo_ids.get(disease_id),
            cache_dir=args.cache_dir,
            offline=args.offline,
        )

    gwas = {
        disease_id: gwas_gene_scores(payload, mondo_ids.get(disease_id))
        for disease_id, payload in payloads.items()
    }

    contract = build_contract(
        diseases=diseases,
        permutations=args.permutations,
        seed=args.seed,
        retrieved={
            disease_id: payload.get("retrieved_at", "unknown")
            for disease_id, payload in payloads.items()
        },
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    evaluation = evaluate_convergence(
        gwas, expression, permutations=args.permutations, seed=args.seed
    )
    aggregate = evaluation["aggregate"]

    results_path = args.output_dir / f"gwas_expression_{contract.contract_id}.json"
    results_payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "parameters": {"permutations": args.permutations, "seed": args.seed},
        "aggregate": aggregate,
        "per_disease": evaluation["per_disease"],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(results_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    ledger = ClaimsLedger(args.output_dir / "claims_ledger.jsonl")
    record = ledger.append(
        contract,
        observed={
            "mean_overlap_ratio": aggregate["mean_overlap_ratio"],
            "fraction_significant": aggregate["fraction_significant"],
            "total_overlap": aggregate["total_overlap"],
        },
        summary=(
            f"GWAS x expression convergence over {aggregate['evaluated_diseases']} diseases: "
            f"mean overlap ratio {aggregate['mean_overlap_ratio']:.2f}x, "
            f"{aggregate['fraction_significant']:.2f} significant at p<=0.05, "
            f"{aggregate['total_overlap']} convergent genes."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "convergence metrics")],
        limitations=[
            "Expression consensus is curated, not re-derived from raw GEO matrices.",
            "GWAS genes are nearest-gene annotations, not causal assignments.",
            "Convergence is candidate prioritization, not functional validation.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "aggregate": aggregate,
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
        "per_disease": evaluation["per_disease"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--permutations", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--include",
        nargs="+",
        default=["tuberculosis"],
        help=(
            "additional disease slugs beyond the CI-validated modules "
            "(default: tuberculosis, which has a derived consensus and a MONDO id)"
        ),
    )
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--offline", action="store_true", help="use cached GWAS data only")
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
