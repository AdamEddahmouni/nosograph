#!/usr/bin/env python
"""Run the pathway-aggregated mechanism-transfer hold-out experiment.

Follow-up to ``hyp_87ddc544c888`` (refuted at gene level). The question is
unchanged, but candidate genes are ranked through similarity-weighted *pathway*
sharing instead of per-gene sharing, using each module's ``pathways.json``
``key_components``. The design (hold-out positives, frequency baseline,
size-preserving permutation null) matches the original so the results are
comparable.

The contract is registered from the design before any result is computed, and
the verdict is derived mechanically from its thresholds.

Example::

    python scripts/run_mechanism_pathway.py --offline
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.mechanism_map import (
    curated_disease_ids,
    evaluate_pathway_holdout,
    load_gene_sets,
    load_pathway_sets,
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

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "mechanism_map"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def load_cached_ot(disease_id: str, *, cache_dir: Path) -> dict[str, Any]:
    """Read the Open Targets snapshot cached by ``run_mechanism_holdout.py``."""
    path = cache_dir / f"{disease_id}.json"
    if not path.is_file():
        raise SystemExit(
            f"no cached Open Targets data for '{disease_id}' at {path}; "
            "run scripts/run_mechanism_holdout.py once to populate it"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def build_contract(k: int, permutations: int, seed: int, diseases: list[str]) -> HypothesisContract:
    return HypothesisContract(
        title="Pathway-level cross-disease transfer predicts held-out Open Targets associations",
        question=(
            "For each curated disease, do genes in pathways shared with other curated "
            "disease modules rank Open Targets associations (held out from that disease's "
            "own module) above chance, better than per-gene transfer did?"
        ),
        rationale=(
            "The gene-level transfer was refuted (hyp_87ddc544c888): per-gene sharing is "
            "sparse and noisy. Aggregating at pathway level first should denoise the signal, "
            "because many genes carry one pathway's evidence together."
        ),
        data_sources=[
            "curated disease modules: " + ", ".join(diseases),
            "pathway membership from each module's pathways.json key_components",
            "Open Targets cached snapshot under src/data/mechanism_map (same as hyp_87ddc544c888)",
            f"k={k}; permutations={permutations}; seed={seed}",
        ],
        predictions=[
            Prediction(
                statement=f"Mean precision@{k} of the pathway transfer ranking is at least 0.10",
                metric="mean_precision_at_k",
                direction="at_least",
                threshold=0.10,
            ),
            Prediction(
                statement="Pathway ranking beats the disease-frequency baseline",
                metric="precision_delta_vs_frequency",
                direction="at_least",
                threshold=0.0,
            ),
            Prediction(
                statement="At least half of the evaluated diseases beat their permutation null at p<=0.05",
                metric="fraction_significant",
                direction="at_least",
                threshold=0.5,
            ),
        ],
        baseline=Baseline(
            name="unweighted disease frequency",
            description="Rank candidates by how many other diseases contain the gene.",
        ),
        metrics=[
            MetricSpec(
                name="mean_precision_at_k",
                definition=f"Mean over diseases of precision@{k} of the pathway ranking.",
            ),
            MetricSpec(
                name="precision_delta_vs_frequency",
                definition="Mean pathway precision@k minus the frequency baseline.",
            ),
            MetricSpec(
                name="fraction_significant",
                definition=f"Fraction of diseases beating the {permutations}-permutation null at p<=0.05.",
            ),
        ],
        controls=Controls(
            positive=(
                "Module genes are compared with the full Open Targets list and the "
                "overlap is reported (module_ot_overlap)."
            ),
            negative=(
                "Permutation null: each other disease's gene set is resampled from the "
                "module universe with its size preserved, and pathway membership is "
                "rebuilt from the shuffled genes, then the ranking is recomputed."
            ),
            confounders=[
                "Open Targets association depth differs between diseases",
                "modules were partly scaffolded from Open Targets, so shared pathway members may reflect source reuse",
                "pathway membership is curated text (key_components), not a computed enrichment",
                "only eight curated diseases are available",
            ],
        ),
        analysis_plan=(
            "Exclude the target's own genes from candidates and its own module genes from "
            "the positives. Rank through pathway weights (similarity-weighted, size-normalized). "
            "Report precision@k, frequency baseline, permutation p-value and positive-control "
            "overlap per disease, then evaluate the aggregate metrics against the thresholds."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    diseases = curated_disease_ids()
    if len(diseases) < 3:
        raise SystemExit(f"need at least three curated diseases, found {diseases}")
    gene_sets = load_gene_sets(diseases)
    pathway_sets = load_pathway_sets(diseases)

    contract = build_contract(args.k, args.permutations, args.seed, diseases)
    contract_path = pre_register(contract, args.output_dir / "contracts")

    per_disease: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for disease_id in diseases:
        payload = load_cached_ot(disease_id, cache_dir=args.cache_dir)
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
            result = evaluate_pathway_holdout(
                disease_id,
                pathway_sets,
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

    results_path = args.output_dir / f"mechanism_pathway_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {"k": args.k, "permutations": args.permutations, "seed": args.seed},
        "aggregate": aggregate,
        "per_disease": per_disease,
        "skipped": skipped,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed={
            "mean_precision_at_k": aggregate["mean_precision_at_k"],
            "precision_delta_vs_frequency": aggregate["precision_delta_vs_frequency"],
            "fraction_significant": aggregate["fraction_significant"],
        },
        summary=(
            f"Pathway transfer precision@{args.k}={aggregate['mean_precision_at_k']:.3f} "
            f"vs frequency baseline {aggregate['mean_baseline_precision_at_k']:.3f} "
            f"(delta {aggregate['precision_delta_vs_frequency']:+.3f}); "
            f"{sum(r['null_p_value'] <= 0.05 for r in per_disease)}/{evaluated} diseases "
            "beat the permutation null (p<=0.05)."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "per-disease pathway hold-out")],
        limitations=[
            "Only curated disease modules with cached Open Targets data are evaluated.",
            "Pathway membership is curated text, not a computed gene-set enrichment.",
            "Cross-disease sharing can reflect shared data sources rather than shared biology.",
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
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--permutations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Accepted for symmetry with run_mechanism_holdout.py; this runner only uses the cache",
    )
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
