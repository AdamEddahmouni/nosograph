#!/usr/bin/env python
"""Run the cross-disease mechanism-transfer hold-out experiment.

Workflow (the trust layer in action):

1. Build the hypothesis contract from the *design* only (k, seed,
   permutation count) and register it -- before any result is computed.
2. Load the curated disease modules and their Open Targets associations
   (cached under ``src/data/``; ``--offline`` refuses to hit the network).
3. For every disease, rank candidate genes using only the *other* diseases
   and score the ranking against Open Targets associations that are held out
   from that disease's own module.
4. Append the observed metrics to the claims ledger. The supported/refuted
   verdict is derived from the pre-registered thresholds, not chosen now.

Example::

    python scripts/run_mechanism_holdout.py --k 10 --permutations 200
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.mechanism_map import (
    curated_disease_ids,
    evaluate_holdout,
    load_gene_sets,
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
from med_research.diseases.base import Disease
from med_research.diseases.scaffold import fetch_ot_associated_targets, search_efo_id
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "mechanism_map"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    """Repository-relative path when possible, so ledger entries are portable."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT)
    except ValueError:
        return resolved


def load_ot_targets(
    disease_id: str,
    *,
    cache_dir: Path,
    max_targets: int,
    refresh: bool = False,
    offline: bool = False,
) -> dict[str, Any]:
    """Return cached Open Targets associations, fetching them when allowed."""
    cache_path = cache_dir / f"{disease_id}.json"
    if cache_path.exists() and not refresh:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    if offline:
        raise SystemExit(
            f"--offline requested but no cached Open Targets data for '{disease_id}' "
            f"at {cache_path}"
        )
    name = Disease(disease_id).profile.name
    efo_id = search_efo_id(name)
    targets = fetch_ot_associated_targets(efo_id, max_targets) if efo_id else []
    payload = {
        "disease_id": disease_id,
        "disease_name": name,
        "efo_id": efo_id,
        "max_targets": max_targets,
        "targets": targets,
        "fetched_at": iso_utc(),
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return payload


def build_contract(k: int, permutations: int, seed: int, diseases: list[str]) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    return HypothesisContract(
        title="Cross-disease transfer predicts held-out Open Targets associations",
        question=(
            "For each curated disease, do genes shared with other curated disease "
            "modules rank Open Targets associations (held out from that disease's "
            "own module) above chance?"
        ),
        rationale=(
            "Shared genetic architecture between diseases should carry transferable "
            "information. Scoring a target disease only from the other diseases makes "
            "the evaluation a genuine hold-out; a permutation null and an unweighted "
            "frequency baseline keep a positive result from being trivial."
        ),
        data_sources=[
            "curated disease modules: " + ", ".join(diseases),
            "Open Targets Platform associatedTargets (fetched live, cached under src/data/)",
            f"k={k}; permutations={permutations}; seed={seed}",
        ],
        predictions=[
            Prediction(
                statement=(
                    f"Mean precision@{k} of the similarity-weighted transfer ranking "
                    "is at least 0.10"
                ),
                metric="mean_precision_at_k",
                direction="at_least",
                threshold=0.10,
            ),
            Prediction(
                statement="Similarity-weighted ranking beats the disease-frequency baseline",
                metric="precision_delta_vs_frequency",
                direction="at_least",
                threshold=0.0,
            ),
            Prediction(
                statement=(
                    "At least half of the evaluated diseases beat their permutation null at p<=0.05"
                ),
                metric="fraction_significant",
                direction="at_least",
                threshold=0.5,
            ),
        ],
        baseline=Baseline(
            name="unweighted disease frequency",
            description=(
                "Rank candidates by how many other diseases contain the gene, ignoring "
                "disease similarity."
            ),
        ),
        metrics=[
            MetricSpec(
                name="mean_precision_at_k",
                definition=(
                    f"Mean over diseases of |top-{k} ranked genes ∩ held-out Open Targets "
                    f"symbols| / {k}"
                ),
            ),
            MetricSpec(
                name="precision_delta_vs_frequency",
                definition=(
                    "Mean precision@k of the similarity-weighted ranking minus the same "
                    "quantity for the frequency baseline."
                ),
            ),
            MetricSpec(
                name="fraction_significant",
                definition=(
                    f"Fraction of diseases whose observed precision@{k} beats the "
                    f"{permutations}-permutation null at p<=0.05."
                ),
            ),
        ],
        controls=Controls(
            positive=(
                "Module genes are compared with the full Open Targets association list "
                "and the overlap is reported (module_ot_overlap)."
            ),
            negative=(
                "Permutation null: each other disease's gene set is resampled from the "
                "module universe with its size preserved, then the ranking is recomputed."
            ),
            confounders=[
                "Open Targets association depth differs between diseases",
                "modules were partly scaffolded from Open Targets, so shared genes may reflect source reuse",
                "only eight curated diseases are available",
            ],
        ),
        analysis_plan=(
            "Exclude the target's own genes from candidates and exclude the target's own "
            "module genes from the positives (true hold-out). Report precision@k, the "
            "frequency baseline, the permutation p-value and the positive-control overlap "
            "for every disease, then evaluate the aggregate metrics against the "
            "pre-registered thresholds."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    diseases = curated_disease_ids()
    if len(diseases) < 3:
        raise SystemExit(f"need at least three curated diseases, found {diseases}")
    gene_sets = load_gene_sets(diseases)

    contract = build_contract(args.k, args.permutations, args.seed, diseases)
    contract_dir = args.output_dir / "contracts"
    contract_path = pre_register(contract, contract_dir)

    per_disease: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for disease_id in diseases:
        payload = load_ot_targets(
            disease_id,
            cache_dir=args.cache_dir,
            max_targets=args.max_ot,
            refresh=args.refresh,
            offline=args.offline,
        )
        module_genes = gene_sets[disease_id]
        ot_symbols = {str(t.get("symbol", "")).upper() for t in payload.get("targets", [])}
        ot_symbols.discard("")
        held_out = ot_symbols - module_genes
        if not ot_symbols:
            skipped.append({"disease_id": disease_id, "reason": "no Open Targets data"})
            continue
        if not held_out:
            skipped.append(
                {"disease_id": disease_id, "reason": "Open Targets list fully covered by module"}
            )
            continue
        try:
            result = evaluate_holdout(
                disease_id,
                gene_sets,
                held_out,
                k=args.k,
                n_permutations=args.permutations,
                seed=args.seed,
            )
        except ValueError as exc:
            skipped.append({"disease_id": disease_id, "reason": str(exc)})
            continue
        row = result.to_dict()
        row["efo_id"] = payload.get("efo_id")
        row["module_ot_overlap"] = round(len(module_genes & ot_symbols) / len(ot_symbols), 4)
        per_disease.append(row)

    if not per_disease:
        raise SystemExit("no disease could be evaluated; see skipped reasons")

    evaluated = len(per_disease)
    mean_precision = sum(r["precision_at_k"] for r in per_disease) / evaluated
    mean_baseline = sum(r["baseline_precision_at_k"] for r in per_disease) / evaluated
    fraction_significant = sum(r["null_p_value"] <= 0.05 for r in per_disease) / evaluated
    aggregate = {
        "evaluated_diseases": evaluated,
        "mean_precision_at_k": round(mean_precision, 4),
        "mean_baseline_precision_at_k": round(mean_baseline, 4),
        "precision_delta_vs_frequency": round(mean_precision - mean_baseline, 4),
        "fraction_significant": round(fraction_significant, 4),
        "mean_enrichment_factor": round(
            sum(r["enrichment_factor"] for r in per_disease) / evaluated, 4
        ),
    }

    results_path = args.output_dir / f"mechanism_holdout_{contract.contract_id}.json"
    results_payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "parameters": {
            "k": args.k,
            "permutations": args.permutations,
            "seed": args.seed,
            "max_ot": args.max_ot,
        },
        "aggregate": aggregate,
        "per_disease": per_disease,
        "skipped": skipped,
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
            "mean_precision_at_k": aggregate["mean_precision_at_k"],
            "precision_delta_vs_frequency": aggregate["precision_delta_vs_frequency"],
            "fraction_significant": aggregate["fraction_significant"],
        },
        summary=(
            f"Cross-disease transfer precision@{args.k}={aggregate['mean_precision_at_k']:.3f} "
            f"vs frequency baseline {aggregate['mean_baseline_precision_at_k']:.3f} "
            f"(delta {aggregate['precision_delta_vs_frequency']:+.3f}); "
            f"{sum(r['null_p_value'] <= 0.05 for r in per_disease)}/{evaluated} diseases "
            "beat the permutation null (p<=0.05)."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "per-disease hold-out metrics")],
        limitations=[
            "Only curated disease modules with Open Targets data are evaluated.",
            "Cross-disease sharing can reflect shared data sources rather than shared biology.",
            "A precision@k result is an association-recovery measure, not causal validation.",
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
        "per_disease": per_disease,
        "skipped": skipped,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=10, help="precision@k cut-off")
    parser.add_argument(
        "--permutations", type=int, default=200, help="permutation-null samples per disease"
    )
    parser.add_argument("--seed", type=int, default=0, help="RNG seed for the null")
    parser.add_argument(
        "--max-ot", type=int, default=200, help="max Open Targets associations per disease"
    )
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--refresh", action="store_true", help="ignore the Open Targets cache")
    parser.add_argument("--offline", action="store_true", help="use the cache only")
    args = parser.parse_args(argv)
    summary = run(args)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
