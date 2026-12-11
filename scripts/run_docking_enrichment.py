#!/usr/bin/env python
"""Redocking validation with decoy enrichment for the Vina docking stack.

Design (the evaluation half of discovery item 7): take a target with a
co-crystallized ligand, dock that native ligand together with a library of
unrelated approved drugs ("decoys"), and ask whether the native ligand ranks
above the decoys. A report that only lists top docking scores cannot answer
that; this one reports ROC-AUC, enrichment factors and a permutation p-value.

The native ligand's SMILES is fetched from RCSB and cached under ``src/data/``.
The docking stack must be live (RDKit + Meeko + BioPython + the Vina binary).

Example::

    python scripts/run_docking_enrichment.py --target BLK --native-comp FPX --workers 4
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import requests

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
from med_research.pipeline.virtual_screening.docking import DockingEngine, prepare_receptor
from med_research.pipeline.virtual_screening.enrichment import evaluate_enrichment
from med_research.pipeline.virtual_screening.screening import build_compound_library

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "docking_validation"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"
RCSB_CHEMCOMP = "https://data.rcsb.org/rest/v1/core/chemcomp/{comp_id}"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def fetch_native_smiles(comp_id: str, *, cache_dir: Path) -> str:
    """Return the RCSB chemical-component SMILES, cached on disk."""
    cache_path = cache_dir / f"{comp_id}.json"
    if cache_path.exists():
        return str(json.loads(cache_path.read_text(encoding="utf-8"))["smiles"])
    response = requests.get(
        RCSB_CHEMCOMP.format(comp_id=comp_id),
        timeout=60,
        headers={"User-Agent": "NosoGraph/0.2 (research; docking-validation)"},
    )
    response.raise_for_status()
    descriptor = response.json().get("rcsb_chem_comp_descriptor") or {}
    smiles = str(descriptor.get("SMILES_stereo") or descriptor.get("SMILES") or "")
    if not smiles:
        raise SystemExit(f"no SMILES published for ligand {comp_id}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"comp_id": comp_id, "smiles": smiles}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return smiles


def build_contract(
    *,
    target: str,
    native_id: str,
    disease: str,
    pdb_id: str,
    docked_estimate: int,
) -> HypothesisContract:
    """The prospective claim, registered before any docking score exists."""
    return HypothesisContract(
        title=f"Prospective redocking validation for {target}",
        question=(
            f"Does AutoDock Vina rank the co-crystallized ligand of {target} "
            f"({pdb_id}) above a decoy library of approved drugs?"
        ),
        rationale=(
            "A retrospective grid derived from the native ligand could flatter the "
            "docking setup. Registering the rank and AUC bars before the run makes "
            "the validation falsifiable; the decoy library is unrelated approved "
            "drugs so the native ligand has to win on shape complementarity."
        ),
        data_sources=[
            f"RCSB structure {pdb_id} (chain A, ligand {native_id})",
            f"decoy library: {disease} module approved drugs with published SMILES",
            "AutoDock Vina 1.2.7 via the project helper",
            f"expected docked compounds: {docked_estimate}",
        ],
        predictions=[
            Prediction(
                statement="The native ligand ranks in the top five docked compounds",
                metric="native_rank",
                direction="at_most",
                threshold=5,
            ),
            Prediction(
                statement="The native ligand's AUC against decoys is at least 0.6667",
                metric="auc",
                direction="at_least",
                threshold=0.6667,
            ),
            Prediction(
                statement="At least ten compounds dock successfully",
                metric="docked",
                direction="at_least",
                threshold=10,
            ),
        ],
        baseline=Baseline(
            name="random decoy ranking",
            description=(
                "With one active among N compounds the chance AUC is 0.5 and the "
                "expected rank is (N+1)/2."
            ),
        ),
        metrics=[
            MetricSpec(
                name="native_rank",
                definition="1-based position of the native ligand in the score ranking.",
            ),
            MetricSpec(
                name="auc",
                definition="ROC-AUC of the native ligand against the decoy compounds.",
            ),
            MetricSpec(
                name="docked",
                definition="Number of compounds with a successful Vina score.",
            ),
        ],
        controls=Controls(
            positive="The native ligand is present in the docked library by construction.",
            negative="Decoy drugs are unrelated to the target pocket.",
            confounders=[
                "one active per target makes AUC and EF coarse",
                "decoys are approved drugs, not property-matched decoys",
                "Vina scoring has a limited dynamic range for large ligands",
                "the grid is derived from the native ligand, which favours redocking",
            ],
        ),
        analysis_plan=(
            "Dock the native ligand together with the decoy library into the "
            "ligand-derived grid, rank by best Vina score (more negative first), and "
            "evaluate native rank, AUC and successful-docking count against the "
            "pre-registered bars."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    engine = DockingEngine()
    status = engine.get_status()
    if not status.get("docking_possible"):
        raise SystemExit(f"docking stack is not available: {status}")

    targets = engine.get_dockable_targets()
    if args.target not in targets:
        raise SystemExit(f"target {args.target!r} is not dockable; choose from {sorted(targets)}")
    target_config = targets[args.target]

    native_smiles = fetch_native_smiles(args.native_comp, cache_dir=args.cache_dir)
    native_id = f"native_{args.native_comp}"
    library = build_compound_library(args.disease)
    library.append(
        {
            "id": native_id,
            "name": f"Native ligand {args.native_comp}",
            "type": "Small Molecule",
            "target": args.target,
            "mechanism": "co-crystallized ligand",
            "category": "native",
            "smiles": native_smiles,
        }
    )

    receptor = prepare_receptor(args.target, target_config)
    if not receptor:
        raise SystemExit(f"receptor preparation failed for {args.target}")
    ligand_paths = engine.prepare_all_ligands(library)
    prepared = {key: value for key, value in ligand_paths.items() if value}
    if native_id not in prepared:
        raise SystemExit("native ligand could not be prepared")

    contract: HypothesisContract | None = None
    if args.claim:
        contract = build_contract(
            target=args.target,
            native_id=native_id,
            disease=args.disease,
            pdb_id=str(target_config.get("pdb_id") or ""),
            docked_estimate=len(prepared),
        )
        pre_register(contract, args.output_dir / "contracts")

    results = engine.dock_target(
        args.target,
        ligand_ids=list(prepared),
        receptor_paths={args.target: receptor},
        ligand_paths=prepared,
        max_workers=args.workers,
    )

    raw_scores: dict[str, float] = {}
    scores: dict[str, float] = {}
    for drug_id, result in results.items():
        best = result.get("best_score")
        if best is None:
            continue
        raw_scores[drug_id] = float(best)
        # Vina reports negative kcal/mol: more negative is better, so flip.
        scores[drug_id] = -float(best)

    ranking = sorted(scores, key=lambda key: (-scores[key], key))
    enrichment: dict[str, Any] = evaluate_enrichment(
        scores,
        {native_id},
        cutoff=args.cutoff,
        permutations=args.permutations,
        seed=args.seed,
        score_basis="vina",
    )
    enrichment.update(
        {
            "target": args.target,
            "disease": args.disease,
            "pdb_id": target_config.get("pdb_id"),
            "grid_center": target_config.get("grid_center"),
            "grid_size": target_config.get("grid_size"),
            "native_ligand": native_id,
            "native_rank": ranking.index(native_id) + 1 if native_id in ranking else None,
            "docked": len(scores),
            "attempted": len(prepared),
            "raw_vina_scores": dict(sorted(raw_scores.items(), key=lambda kv: kv[1])),
        }
    )

    output = args.output_dir / f"docking_enrichment_{args.target}.json"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(enrichment, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    claim_info: dict[str, Any] | None = None
    if args.claim and contract is not None:
        observed: dict[str, float] = {
            "auc": float(enrichment["auc"]),
            "docked": float(enrichment["docked"]),
        }
        if enrichment["native_rank"] is not None:
            observed["native_rank"] = float(enrichment["native_rank"])
        record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
            contract,
            observed=observed,
            summary=(
                f"{args.target} prospective redocking: native {native_id} rank "
                f"{enrichment['native_rank']}, AUC {enrichment['auc']}, "
                f"{enrichment['docked']} compounds docked."
            ),
            artifacts=[artifact_ref(_portable_path(output), "docking enrichment report")],
            limitations=[
                "one active per target: AUC and EF are coarse",
                "the grid is derived from the native ligand",
            ],
        )
        claim_info = {
            "status": record.status,
            "contract_id": contract.contract_id,
            "contract_hash": contract.content_hash,
        }

    enrichment["results_path"] = str(_portable_path(output))
    if claim_info is not None:
        enrichment["claim"] = claim_info
    return enrichment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="BLK")
    parser.add_argument("--native-comp", default="FPX", help="RCSB chemcomp id")
    parser.add_argument("--disease", default="sle", help="module supplying the decoy library")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cutoff", type=int, default=5)
    parser.add_argument("--permutations", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--claim",
        action="store_true",
        help="pre-register the validation contract before docking and record the outcome",
    )
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
