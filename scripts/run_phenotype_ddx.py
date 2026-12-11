#!/usr/bin/env python
"""Run the phenotype-driven differential-diagnosis experiment.

Question: can an HPO phenotype profile identify the right disease among
thousands of candidates -- and can the curated disease modules' gene-derived
phenotypes find their own disease?

Workflow (the trust layer in action):

1. Download/cache the HPO annotation, gene-phenotype, HPO and MONDO artifacts
   under ``src/data/phenotype_ddx/`` (``--offline`` refuses the network).
2. Build MONDO-merged disease phenotype profiles from HPOA and benchmark
   half-profile differential diagnosis (leave-one-out) with
   information-content-weighted Jaccard similarity over ancestor-closed terms.
3. Derive each curated module's phenotype profile from its genes and rank the
   true disease among the same candidates.
4. Pre-register the contract from the design, then append the observed
   metrics to the claims ledger -- the verdict is derived from the
   pre-registered thresholds, not chosen after seeing the numbers.

Example::

    python scripts/run_phenotype_ddx.py --max-evaluated 400
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import requests

from med_research.biomed.mechanism_map import curated_disease_ids, load_gene_sets
from med_research.biomed.phenotype_similarity import (
    ancestor_closure,
    apply_closure,
    build_index,
    evaluate_leave_one_out,
    idf_weights,
    merge_hpoa_by_mondo,
    parse_hpoa,
    parse_obo,
    parse_obo_xrefs,
    rank_candidates,
)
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
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "phenotype_ddx"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"

SOURCES = {
    "phenotype.hpoa": "https://purl.obolibrary.org/obo/hp/hpoa/phenotype.hpoa",
    "genes_to_phenotype.txt": "https://purl.obolibrary.org/obo/hp/hpoa/genes_to_phenotype.txt",
    "hp.obo": "https://purl.obolibrary.org/obo/hp.obo",
    "mondo.obo": "https://purl.obolibrary.org/obo/mondo.obo",
}


def fetch_source(name: str, *, cache_dir: Path, offline: bool) -> Path:
    """Return a cached HPO/MONDO artifact, downloading it when allowed."""
    path = cache_dir / name
    if path.exists():
        return path
    if offline:
        raise SystemExit(f"--offline requested but {name} is not cached at {path}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    response = requests.get(SOURCES[name], timeout=180)
    response.raise_for_status()
    path.write_bytes(response.content)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _hpoa_version(path: Path) -> str:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:10]:
        if line.startswith("#version:"):
            return line.split(":", 1)[1].strip()
    return "unknown"


def gene_to_hpo(path: Path) -> dict[str, set[str]]:
    """Map uppercase gene symbol -> HPO terms from ``genes_to_phenotype.txt``."""
    mapping: dict[str, set[str]] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line.startswith(("ncbi_gene_id", "#")):
            continue
        fields = line.split("\t")
        if len(fields) < 3:
            continue
        symbol, hpo_id = fields[1].strip().upper(), fields[2].strip()
        if symbol and hpo_id.startswith("HP:"):
            mapping.setdefault(symbol, set()).add(hpo_id)
    return mapping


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


def build_contract(
    *,
    protocol: str,
    hpo_version: str,
    digests: dict[str, str],
    seed: int,
    max_evaluated: int,
    min_terms: int,
    diseases: list[str],
) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    strict = protocol == "strict"
    if strict:
        question = (
            "Given half of a rare disease's HPO phenotypes, does the true disease "
            "rank first among thousands of MONDO-merged candidates when its remaining "
            "half is the only profile it may match -- and do gene-derived module "
            "phenotypes rank their own disease highly?"
        )
        analysis = (
            "The case half is removed from the true disease's candidate profile, so "
            "only shared ancestors and other diseases' annotations can match it."
        )
    else:
        question = (
            "Given half of a rare disease's HPO phenotypes, does the true disease "
            "rank first among thousands of MONDO-merged candidates whose full "
            "profiles are available -- and do gene-derived module phenotypes rank "
            "their own disease highly?"
        )
        analysis = (
            "Every candidate keeps its full profile (standard differential-diagnosis "
            "setup); the case is still closed after splitting."
        )
    return HypothesisContract(
        title="HPO phenotype similarity identifies the correct disease",
        question=question,
        rationale=(
            "Phenotype similarity is a standard differential-diagnosis signal. "
            "Splitting each disease's terms before ancestor closure keeps the "
            "benchmark honest, and the module application tests whether curated "
            "gene sets carry usable phenotype information."
        ),
        data_sources=[
            f"HPO annotations release {hpo_version} (phenotype.hpoa, genes_to_phenotype.txt)",
            "hp.obo and mondo.obo from purl.obolibrary.org",
            "curated disease modules: " + ", ".join(diseases),
            *[f"{name} sha256:{digest}" for name, digest in sorted(digests.items())],
            f"protocol={protocol}; seed={seed}; max_evaluated={max_evaluated}; "
            f"min_terms={min_terms}",
        ],
        predictions=[
            Prediction(
                statement="Leave-one-out top-1 accuracy is at least 0.50",
                metric="loo_top1_accuracy",
                direction="at_least",
                threshold=0.50,
            ),
            Prediction(
                statement="Leave-one-out top-5 accuracy is at least 0.80",
                metric="loo_top5_accuracy",
                direction="at_least",
                threshold=0.80,
            ),
            Prediction(
                statement=(
                    "At least half of the curated modules rank their own disease "
                    "in the top 10 candidates"
                ),
                metric="module_top10_fraction",
                direction="at_least",
                threshold=0.50,
            ),
        ],
        baseline=Baseline(
            name="random candidate",
            description="Uniform random ranking has expected top-1 = 1 / candidate count.",
        ),
        metrics=[
            MetricSpec(
                name="loo_top1_accuracy",
                definition="Fraction of half-profile cases whose true disease ranks first.",
            ),
            MetricSpec(
                name="loo_top5_accuracy",
                definition="Fraction of half-profile cases whose true disease ranks in the top five.",
            ),
            MetricSpec(
                name="module_top10_fraction",
                definition=(
                    "Fraction of curated modules with a mapped MONDO disease whose "
                    "gene-derived phenotype profile ranks it in the top ten candidates."
                ),
            ),
        ],
        controls=Controls(
            positive="Split-half cases must contain the true disease among the candidates.",
            negative="Random-ranking expectation is reported as random_top1 (1 / candidates).",
            confounders=[
                "phenotype annotation depth varies enormously between diseases",
                "HPOA rows are merged per MONDO id, so closely related entities share evidence",
                "gene-derived module phenotypes include phenotypes annotated to the gene in any disease",
                "ancestor closure is applied after the split to avoid leakage",
            ],
        ),
        analysis_plan=(
            "Merge HPOA by MONDO xref, keep diseases with at least five raw terms, "
            "then for up to max_evaluated diseases split the raw terms in half and "
            "rank all candidates by IC-weighted Jaccard; report top-1, top-5, top-10 "
            "and MRR. " + analysis + " Separately rank the module gene-derived "
            "phenotype profiles and report the true disease's rank when it is a "
            "candidate."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    paths = {
        name: fetch_source(name, cache_dir=args.cache_dir, offline=args.offline) for name in SOURCES
    }
    digests = {name: _digest(path) for name, path in paths.items()}
    hpo_version = _hpoa_version(paths["phenotype.hpoa"])

    closure = ancestor_closure(parse_obo(paths["hp.obo"]))
    xrefs = parse_obo_xrefs(paths["mondo.obo"], prefix_filter=("OMIM", "ORPHA", "DECIPHER"))
    merged = merge_hpoa_by_mondo(parse_hpoa(paths["phenotype.hpoa"]), xrefs)
    pool = {
        disease: frozenset(terms)
        for disease, terms in merged.items()
        if len(terms) >= args.min_terms
    }
    if len(pool) < 100:
        raise SystemExit(f"candidate pool too small ({len(pool)}); check the artifacts")

    diseases = curated_disease_ids()
    for extra in args.include:
        if extra not in diseases:
            diseases.append(extra)

    contract = build_contract(
        protocol=args.protocol,
        hpo_version=hpo_version,
        digests=digests,
        seed=args.seed,
        max_evaluated=args.max_evaluated,
        min_terms=args.min_terms,
        diseases=diseases,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    loo = evaluate_leave_one_out(
        pool,
        closure=closure,
        seed=args.seed,
        min_terms=args.min_terms,
        max_evaluated=args.max_evaluated,
        hold_out_case=args.protocol == "strict",
    )

    gene_sets = load_gene_sets(diseases)
    gene_hpo = gene_to_hpo(paths["genes_to_phenotype.txt"])
    slug_mondo = registry_mondo_ids()

    closed_pool = apply_closure(pool, closure)
    weights = idf_weights(closed_pool)
    index = build_index(closed_pool)
    modules: list[dict[str, Any]] = []
    for slug in sorted(gene_sets):
        raw: set[str] = set()
        matched = 0
        for gene in gene_sets[slug]:
            terms = gene_hpo.get(gene)
            if terms:
                matched += 1
                raw.update(terms)
        profile = apply_closure({"x": raw}, closure)["x"] if raw else frozenset()
        true_mondo = slug_mondo.get(slug)
        entry: dict[str, Any] = {
            "disease_id": slug,
            "mondo_id": true_mondo,
            "module_genes": len(gene_sets[slug]),
            "genes_with_hpo": matched,
            "phenotype_terms": len(profile),
            "true_disease_in_pool": true_mondo in closed_pool if true_mondo else False,
            "rank": None,
            "candidates": len(closed_pool),
            "top5": [],
        }
        if profile and true_mondo:
            ranking = rank_candidates(profile, closed_pool, weights, index)
            positions = {key: pos for pos, (key, _) in enumerate(ranking, 1)}
            entry["rank"] = positions.get(true_mondo)
            entry["top5"] = [key for key, _ in ranking[:5]]
        modules.append(entry)

    judged = [m for m in modules if m["rank"] is not None]
    module_top10_fraction = sum(m["rank"] <= 10 for m in judged) / len(judged) if judged else 0.0
    aggregate: dict[str, Any] = {
        "loo_top1_accuracy": loo["top1_accuracy"],
        "loo_top5_accuracy": loo["top5_accuracy"],
        "module_top10_fraction": round(module_top10_fraction, 4),
        "loo_top10_accuracy": loo["top10_accuracy"],
        "loo_mrr": loo["mrr"],
        "loo_evaluated": loo["evaluated"],
        "candidates": loo["candidates"],
        "random_top1": loo["random_top1"],
        "modules_judged": len(judged),
    }

    results_path = args.output_dir / f"phenotype_ddx_{contract.contract_id}.json"
    results_payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "hpo_release": hpo_version,
        "protocol": args.protocol,
        "parameters": {
            "seed": args.seed,
            "max_evaluated": args.max_evaluated,
            "min_terms": args.min_terms,
        },
        "aggregate": aggregate,
        "leave_one_out": loo,
        "modules": modules,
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
            "loo_top1_accuracy": aggregate["loo_top1_accuracy"],
            "loo_top5_accuracy": aggregate["loo_top5_accuracy"],
            "module_top10_fraction": aggregate["module_top10_fraction"],
        },
        summary=(
            f"Phenotype differential diagnosis ({args.protocol} protocol) over "
            f"{loo['candidates']} MONDO candidates: "
            f"top-1={aggregate['loo_top1_accuracy']:.3f}, top-5={aggregate['loo_top5_accuracy']:.3f}, "
            f"MRR={aggregate['loo_mrr']:.3f}; {sum(m['rank'] <= 10 for m in judged)}/{len(judged)} "
            "modules rank their own disease in the top 10."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "phenotype benchmark metrics")],
        limitations=[
            "HPOA covers rare diseases; common complex diseases are under-represented.",
            "Gene-derived module phenotypes are indirect and include cross-disease annotations.",
            "A high rank is diagnostic evidence, not a clinical diagnosis.",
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
        "modules": modules,
    }


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--protocol",
        choices=("candidate", "strict"),
        default="candidate",
        help=(
            "candidate: standard differential diagnosis (full profiles are candidates); "
            "strict: remove the case half from the true disease's profile"
        ),
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-evaluated", type=int, default=400)
    parser.add_argument("--min-terms", type=int, default=10)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--offline", action="store_true", help="use cached artifacts only")
    parser.add_argument(
        "--include",
        nargs="+",
        default=[],
        help="additional disease slugs beyond the CI-validated modules",
    )
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
