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
    enrichment = evaluate_enrichment(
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
    enrichment["results_path"] = str(_portable_path(output))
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
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
