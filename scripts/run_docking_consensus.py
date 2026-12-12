#!/usr/bin/env python
"""Consensus-scoring re-run of the docking enrichment benchmark (#203).

Follow-up to ``hyp_460d1a8505e8`` / ``hyp_035842cc317d`` (IRAK4) and
``hyp_b01121d8dab9`` (VDR): the global AUC was strong but the pre-registered
EF 1% bar was decided by 2-3 compounds. This run keeps the same cached actives
and property-matched decoys, docks each library in several independent Vina
replicates, and compares a mean-rank consensus score with the single-run
ranking using top-k precision, a bootstrap AUC interval and supported-cut EF.

The contract is registered before any score exists in this run.

Example::

    python scripts/run_docking_consensus.py --replicates 2
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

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
from med_research.pipeline.virtual_screening.decoy_selection import (
    select_property_matched_decoys,
)
from med_research.pipeline.virtual_screening.docking import DockingEngine, prepare_receptor
from med_research.pipeline.virtual_screening.enrichment import evaluate_enrichment

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "publication_docking"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"
TARGETS: tuple[str, ...] = ("IRAK4", "VDR")


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def load_cached(cache_dir: Path, gene: str) -> tuple[dict[str, str], dict[str, str]]:
    actives = json.loads((cache_dir / f"{gene}_actives.json").read_text(encoding="utf-8"))[
        "actives"
    ]
    pool = json.loads((cache_dir / f"{gene}_pool.json").read_text(encoding="utf-8"))["pool"]
    return actives, pool


def build_library(
    actives: dict[str, str], pool: dict[str, str], *, decoys_per_active: int
) -> tuple[list[dict[str, str]], set[str], dict[str, str], dict[str, list[str]]]:
    selection = select_property_matched_decoys(
        {f"active:{key}": smiles for key, smiles in actives.items()},
        {f"decoy:{key}": smiles for key, smiles in pool.items()},
        per_active=decoys_per_active,
    )
    decoys = {
        decoy: pool[decoy.split(":", 1)[1]] for items in selection.values() for decoy in items
    }
    compounds = {**{f"active:{key}": smiles for key, smiles in actives.items()}, **decoys}
    library = [
        {"id": compound_id, "name": compound_id, "smiles": smiles, "target": ""}
        for compound_id, smiles in sorted(compounds.items())
    ]
    return library, {f"active:{key}" for key in actives}, decoys, selection


def rank(scores: dict[str, float]) -> dict[str, int]:
    """1-based rank, best first, ties broken by compound id (deterministic)."""
    ordered = sorted(scores, key=lambda compound: (-scores[compound], compound))
    return {compound: position + 1 for position, compound in enumerate(ordered)}


def consensus_scores(replicates: list[dict[str, float]]) -> dict[str, float]:
    """Mean-rank consensus over compounds present in every replicate.

    Ranks are comparable across replicates even when Vina's score scale drifts;
    the returned score is the negated mean rank so higher is still better.
    """
    common = set(replicates[0])
    for scores in replicates[1:]:
        common &= set(scores)
    ranks = [rank(scores) for scores in replicates]
    return {
        compound: -sum(rep[compound] for rep in ranks) / len(ranks) for compound in sorted(common)
    }


def build_contract(
    *,
    targets: tuple[str, ...],
    library_sizes: dict[str, int],
    replicates: int,
    seed: int,
    scope_note: str = "",
) -> HypothesisContract:
    scope_line = f"Scope: {scope_note}" if scope_note else ""
    return HypothesisContract(
        title="Mean-rank docking consensus improves the enrichment ranking",
        question=(
            "Averaging independent Vina replicates by rank, instead of trusting one "
            "stochastic run, keeps the AUC and improves it over the single-run average?"
        ),
        rationale=(
            "The earlier runs were strong globally (AUC 0.80-0.91) but the pre-registered "
            "1% enrichment bar was decided by 2-3 compounds. Rank consensus targets the "
            "noise that makes such a cut unstable, without changing the decoy sets."
        ),
        data_sources=[
            "cached ChEMBL actives and property-matched decoy pools under src/data/publication_docking",
            "AutoDock Vina 1.2.7 with the project's validated target grids",
            f"targets: {', '.join(targets)}; libraries: {library_sizes}",
            f"replicates={replicates}; seed={seed} (replicate runs are independent Vina searches)",
            *([scope_line] if scope_line else []),
        ],
        predictions=[
            Prediction(
                statement="Mean consensus AUC across targets is at least 0.70",
                metric="mean_consensus_auc",
                direction="at_least",
                threshold=0.70,
            ),
            Prediction(
                statement="Consensus improves mean AUC by at least 0.02 over the single-run average",
                metric="mean_consensus_auc_gain",
                direction="at_least",
                threshold=0.02,
            ),
        ],
        baseline=Baseline(
            name="single Vina run",
            description="The best-score ranking of one stochastic run, as in the original benchmark.",
        ),
        metrics=[
            MetricSpec(name="mean_consensus_auc", definition="Mean AUC of the consensus ranking."),
            MetricSpec(
                name="mean_consensus_auc_gain",
                definition="Mean consensus AUC minus mean single-run AUC.",
            ),
            MetricSpec(
                name="min_top10_precision_lift",
                definition="Minimum over targets of top-10 precision divided by its base rate.",
            ),
        ],
        controls=Controls(
            positive="Actives are experimentally characterized inhibitors of the target.",
            negative="Decoys remain property-matched and topology-dissimilar (Tanimoto < 0.35).",
            confounders=[
                "replicate runs share the same receptor, grid and ligand conformers",
                "rank consensus can only reduce noise that is independent across runs",
                "Vina scoring is a crude approximation of binding free energy",
            ],
        ),
        analysis_plan=(
            "Rebuild the same active/decoy sets from cache, dock each library in N "
            "independent runs, aggregate by mean rank, and compare AUC, top-10 precision "
            "lift and supported-cut EF between the consensus and the run average."
            + (f" {scope_note}" if scope_note else "")
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    engine = DockingEngine()
    if not engine.get_status().get("docking_possible"):
        raise SystemExit("docking stack is not available")

    plans: dict[
        str, tuple[list[dict[str, str]], set[str], dict[str, str], dict[str, list[str]]]
    ] = {}
    library_sizes: dict[str, int] = {}
    for gene in args.targets:
        actives, pool = load_cached(args.cache_dir, gene)
        library, active_ids, decoys, selection = build_library(
            actives, pool, decoys_per_active=args.decoys_per_active
        )
        if args.max_compounds:
            library = library[: args.max_compounds]
        plans[gene] = (library, active_ids, decoys, selection)
        library_sizes[gene] = len(library)

    contract = build_contract(
        targets=args.targets,
        library_sizes=library_sizes,
        replicates=args.replicates,
        seed=args.seed,
        scope_note=args.scope_note,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    per_target: dict[str, Any] = {}
    for gene in args.targets:
        library, active_ids, decoys, selection = plans[gene]
        target_config = engine.get_dockable_targets()[gene]
        receptor = prepare_receptor(gene, target_config)
        if not receptor:
            raise SystemExit(f"receptor preparation failed for {gene}")
        prepared = {
            key: value for key, value in engine.prepare_all_ligands(library).items() if value
        }
        replicates: list[dict[str, float]] = []
        started = time.perf_counter()
        for _ in range(args.replicates):
            results = engine.dock_target(
                gene,
                ligand_ids=list(prepared),
                receptor_paths={gene: receptor},
                ligand_paths=prepared,
                max_workers=args.workers,
            )
            scores = {
                compound: -float(result["best_score"])
                for compound, result in results.items()
                if result.get("best_score") is not None
            }
            replicates.append(scores)
        elapsed = time.perf_counter() - started

        consensus = consensus_scores(replicates)
        single_metrics = [
            evaluate_enrichment(
                scores,
                active_ids,
                cutoff=10,
                permutations=args.permutations,
                seed=args.seed,
                score_basis="vina",
            )
            for scores in replicates
        ]
        consensus_metrics = evaluate_enrichment(
            consensus,
            active_ids,
            cutoff=10,
            permutations=args.permutations,
            seed=args.seed,
            score_basis="vina-consensus",
        )
        single_aucs = [metrics["auc"] for metrics in single_metrics]
        base_rate = len(active_ids & set(consensus)) / len(consensus) if consensus else 0.0
        per_target[gene] = {
            "library": len(library),
            "docked": len(prepared),
            "decoys": len(decoys),
            "elapsed_seconds": round(elapsed, 1),
            "single_aucs": single_aucs,
            "single_ef_1pct": [
                metrics["enrichment_factors"]["ef_1pct"] for metrics in single_metrics
            ],
            "consensus_auc": consensus_metrics["auc"],
            "consensus_auc_ci95": consensus_metrics["auc_ci95"],
            "consensus_ef": consensus_metrics["enrichment_factors"],
            "consensus_ef_cut_sizes": consensus_metrics["enrichment_cut_sizes"],
            "consensus_underpowered": consensus_metrics["underpowered_enrichment_factors"],
            "consensus_top10_precision": consensus_metrics["top_k_precision"],
            "base_rate": round(base_rate, 4),
            "decoy_summary": {
                "actives_with_decoys": sum(1 for items in selection.values() if items),
                "total_decoys": len(decoys),
            },
        }

    mean_consensus_auc = sum(row["consensus_auc"] for row in per_target.values()) / len(
        args.targets
    )
    mean_single_auc = sum(
        sum(row["single_aucs"]) / len(row["single_aucs"]) for row in per_target.values()
    ) / len(args.targets)
    mean_gain = mean_consensus_auc - mean_single_auc
    min_lift = min(
        row["consensus_top10_precision"] / row["base_rate"] if row["base_rate"] else 0.0
        for row in per_target.values()
    )
    observed = {
        "mean_consensus_auc": round(mean_consensus_auc, 4),
        "mean_consensus_auc_gain": round(mean_gain, 4),
        "min_top10_precision_lift": round(min_lift, 4),
    }

    results_path = args.output_dir / f"docking_consensus_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {
            "replicates": args.replicates,
            "seed": args.seed,
            "workers": args.workers,
            "decoys_per_active": args.decoys_per_active,
        },
        "observed": observed,
        "mean_single_auc": round(mean_single_auc, 4),
        "per_target": per_target,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"Consensus docking: mean AUC {observed['mean_consensus_auc']:.3f} vs single-run "
            f"{mean_single_auc:.3f} (gain {observed['mean_consensus_auc_gain']:+.3f}); "
            f"min top-10 precision lift {observed['min_top10_precision_lift']:.2f}x."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "consensus docking metrics")],
        limitations=[
            "Replicates share receptor, grid and ligand conformers; only the search is independent.",
            "Mean-rank consensus targets run-to-run noise, not scoring-function bias.",
            "AUC recovery of ChEMBL actives is not therapeutic validation.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "observed": observed,
        "per_target": per_target,
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replicates", type=int, default=2)
    parser.add_argument("--targets", default="IRAK4,VDR", help="Comma-separated target genes")
    parser.add_argument(
        "--scope-note",
        default="",
        help="Pre-declared justification when the cached library scope is reduced",
    )
    parser.add_argument("--decoys-per-active", type=int, default=10)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--permutations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-compounds", type=int, help="Debug: cap each library")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    args.targets = tuple(
        target.strip().upper() for target in str(args.targets).split(",") if target.strip()
    )
    if not args.targets:
        parser.error("--targets must name at least one target")
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
