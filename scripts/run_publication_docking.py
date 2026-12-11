#!/usr/bin/env python
"""Publication-grade docking enrichment benchmark (#79).

Improves on the single-active redocking validation:

- many real actives from ChEMBL (IC50 <= threshold for the human target),
- property-matched, topology-dissimilar decoys selected from the ChEMBL pool
  (see ``virtual_screening.decoy_selection``),
- one Vina run over actives + decoys against a validated target grid,
- a multi-active enrichment report (AUC, EF, permutation p-value) and a
  pre-registered contract recorded in the claims ledger.

ChEMBL data is cached under ``src/data/publication_docking/`` (``--offline``
reuses it). Docking output is cached by the virtual-screening pipeline.

Example::

    python scripts/run_publication_docking.py --target IRAK4 --decoys-per-active 10
"""

from __future__ import annotations

import argparse
import json
import time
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
from med_research.pipeline.virtual_screening.decoy_selection import (
    molecule_properties,
    select_property_matched_decoys,
    summarize_selection,
)
from med_research.pipeline.virtual_screening.docking import DockingEngine, prepare_receptor
from med_research.pipeline.virtual_screening.enrichment import evaluate_enrichment
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
CHEMBL = "https://www.ebi.ac.uk/chembl/api/data"
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "publication_docking"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def _get_json(url: str, params: dict[str, Any] | None = None, attempts: int = 3) -> dict:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            response = requests.get(
                url,
                params=params,
                timeout=120,
                headers={"User-Agent": "NosoGraph/0.2 (research; docking-benchmark)"},
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise SystemExit(f"ChEMBL request failed after {attempts} attempts: {last}")


def _smiles_of(molecule: dict) -> str:
    return str(((molecule.get("molecule_structures") or {}).get("canonical_smiles")) or "")


def resolve_target(gene: str) -> dict[str, str]:
    data = _get_json(f"{CHEMBL}/target/search.json", {"q": gene, "limit": 10})
    for target in data.get("targets", []):
        if (
            target.get("organism") == "Homo sapiens"
            and target.get("target_type") == "SINGLE PROTEIN"
        ):
            return {
                "target_chembl_id": target["target_chembl_id"],
                "pref_name": target.get("pref_name") or gene,
            }
    raise SystemExit(f"no human single-protein ChEMBL target found for {gene!r}")


def fetch_actives(
    target: dict[str, str],
    *,
    max_actives: int,
    max_ic50_nm: float,
    cache_path: Path,
    offline: bool,
) -> dict[str, str]:
    """Unique active molecules (id -> SMILES) with a strong IC50 on the target."""
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))["actives"]
    if offline:
        raise SystemExit(f"--offline requested but no cached actives at {cache_path}")
    activities = _get_json(
        f"{CHEMBL}/activity.json",
        {
            "target_chembl_id": target["target_chembl_id"],
            "standard_type": "IC50",
            "standard_relation": "=",
            "standard_value__lte": max_ic50_nm,
            "limit": 500,
        },
    ).get("activities", [])
    molecule_ids: list[str] = []
    for activity in activities:
        molecule_id = activity.get("molecule_chembl_id")
        if molecule_id and molecule_id not in molecule_ids:
            molecule_ids.append(molecule_id)
    actives: dict[str, str] = {}
    for molecule_id in molecule_ids:
        if len(actives) >= max_actives:
            break
        molecule = _get_json(f"{CHEMBL}/molecule/{molecule_id}.json")
        smiles = _smiles_of(molecule)
        if smiles:
            actives[molecule_id] = smiles
    payload = {
        "target": target,
        "max_ic50_nm": max_ic50_nm,
        "retrieved_at": iso_utc(),
        "actives": actives,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
    return actives


def fetch_decoy_pool(
    actives: dict[str, str],
    *,
    cache_path: Path,
    offline: bool,
    per_query_limit: int = 1000,
    max_pages: int = 3,
) -> dict[str, str]:
    """ChEMBL molecules inside each active's MW/logP window (id -> SMILES).

    Pages through each property window (``max_pages`` pages of
    ``per_query_limit``) so the pool is large enough for the requested number
    of decoys per active instead of one page.
    """
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))["pool"]
    if offline:
        raise SystemExit(f"--offline requested but no cached decoy pool at {cache_path}")
    pool: dict[str, str] = {}
    for active_id in sorted(actives):
        props = molecule_properties(actives[active_id])
        if props is None:
            continue
        for page in range(max_pages):
            data = _get_json(
                f"{CHEMBL}/molecule.json",
                {
                    "min_full_mwt": round(props["mw"] * 0.85, 1),
                    "max_full_mwt": round(props["mw"] * 1.15, 1),
                    "min_alogp": round(props["logp"] - 0.7, 1),
                    "max_alogp": round(props["logp"] + 0.7, 1),
                    "limit": per_query_limit,
                    "offset": page * per_query_limit,
                },
            )
            molecules = data.get("molecules") or []
            for molecule in molecules:
                molecule_id = molecule.get("molecule_chembl_id")
                smiles = _smiles_of(molecule)
                if molecule_id and smiles and molecule_id not in actives:
                    pool[molecule_id] = smiles
            if not molecules or not (data.get("page_meta") or {}).get("next"):
                break
    cache_path.write_text(
        json.dumps({"retrieved_at": iso_utc(), "pool": pool}, indent=2, sort_keys=True) + "\n",
        "utf-8",
    )
    return pool


def build_contract(
    *,
    target: str,
    gene: str,
    active_count: int,
    decoy_count: int,
    permutations: int,
) -> HypothesisContract:
    """The pre-registered claim, registered before any docking score exists."""
    return HypothesisContract(
        title=f"Property-matched decoy benchmark for {gene} docking",
        question=(
            f"Do {active_count} ChEMBL actives for {gene} rank above {decoy_count} "
            "property-matched, topology-dissimilar decoys in AutoDock Vina docking?"
        ),
        rationale=(
            "A single native ligand cannot estimate enrichment. Many actives with "
            "matched decoys remove the size/lipophilicity shortcut, and the AUC / "
            "EF bars are fixed before docking."
        ),
        data_sources=[
            f"ChEMBL target {target} (Homo sapiens {gene}): IC50-filtered actives",
            "ChEMBL molecule pool filtered by MW +/-15% and logP +/-0.7 per active",
            f"decoy selection: Tanimoto < 0.35 to every active; {permutations} permutations",
            "AutoDock Vina 1.2.7 with the project's validated target grid",
        ],
        predictions=[
            Prediction(
                statement="AUC of actives against matched decoys is at least 0.70",
                metric="auc",
                direction="at_least",
                threshold=0.70,
            ),
            Prediction(
                statement="Enrichment factor at 1% is at least 3.0",
                metric="ef_1pct",
                direction="at_least",
                threshold=3.0,
            ),
            Prediction(
                statement="At least 80% of prepared compounds dock successfully",
                metric="docked_fraction",
                direction="at_least",
                threshold=0.80,
            ),
        ],
        baseline=Baseline(
            name="chance enrichment",
            description="Random ranking gives AUC 0.5 and EF 1.0.",
        ),
        metrics=[
            MetricSpec(name="auc", definition="ROC-AUC of actives vs decoys by Vina score."),
            MetricSpec(
                name="ef_1pct", definition="Enrichment factor in the top 1% of the library."
            ),
            MetricSpec(
                name="docked_fraction",
                definition="Docked compounds divided by attempted compounds.",
            ),
        ],
        controls=Controls(
            positive="Actives are experimentally characterized inhibitors of the target.",
            negative=(
                "Decoys are property-matched and topology-dissimilar (Tanimoto < 0.35 "
                "to every active)."
            ),
            confounders=[
                "ChEMBL IC50 values mix assay formats and cell-free/cellular contexts",
                "matched decoys are not guaranteed to be non-binders",
                "the validated grid was derived from one co-crystallized ligand",
                "Vina scoring is a crude approximation of binding free energy",
            ],
        ),
        analysis_plan=(
            "Select actives (IC50 cutoff), build per-active property windows in ChEMBL, "
            "pick exclusive decoys with Tanimoto < 0.35 to all actives, dock everything "
            "against the validated grid, and report AUC, EF at 1/5/10% and the "
            "permutation p-value."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    target = resolve_target(args.gene)
    actives = fetch_actives(
        target,
        max_actives=args.max_actives,
        max_ic50_nm=args.max_ic50_nm,
        cache_path=args.cache_dir / f"{args.gene}_actives.json",
        offline=args.offline,
    )
    if len(actives) < 5:
        raise SystemExit(f"need at least five actives with SMILES, found {len(actives)}")
    pool = fetch_decoy_pool(
        actives,
        cache_path=args.cache_dir / f"{args.gene}_pool.json",
        offline=args.offline,
    )
    selection = select_property_matched_decoys(
        {f"active:{key}": smiles for key, smiles in actives.items()},
        {f"decoy:{key}": smiles for key, smiles in pool.items()},
        per_active=args.decoys_per_active,
    )
    decoys = {
        decoy: pool[decoy.split(":", 1)[1]] for items in selection.values() for decoy in items
    }
    active_ids = {f"active:{key}" for key in actives}
    if not decoys:
        raise SystemExit("no property-matched decoys were selected")

    engine = DockingEngine()
    if not engine.get_status().get("docking_possible"):
        raise SystemExit("docking stack is not available")
    targets = engine.get_dockable_targets()
    if args.target not in targets:
        raise SystemExit(f"target {args.target!r} is not dockable; choose from {sorted(targets)}")
    target_config = targets[args.target]

    contract = build_contract(
        target=target["target_chembl_id"],
        gene=args.gene,
        active_count=len(actives),
        decoy_count=len(decoys),
        permutations=args.permutations,
    )
    pre_register(contract, args.output_dir / "contracts")

    library = [
        {"id": compound_id, "name": compound_id, "smiles": smiles, "target": args.gene}
        for compound_id, smiles in sorted(
            {**{f"active:{k}": v for k, v in actives.items()}, **decoys}.items()
        )
    ]
    receptor = prepare_receptor(args.target, target_config)
    if not receptor:
        raise SystemExit(f"receptor preparation failed for {args.target}")
    ligand_paths = engine.prepare_all_ligands(library)
    prepared = {key: value for key, value in ligand_paths.items() if value}
    results = engine.dock_target(
        args.target,
        ligand_ids=list(prepared),
        receptor_paths={args.target: receptor},
        ligand_paths=prepared,
        max_workers=args.workers,
    )

    scores: dict[str, float] = {}
    raw_scores: dict[str, float] = {}
    for compound_id, result in results.items():
        best = result.get("best_score")
        if best is None:
            continue
        raw_scores[compound_id] = float(best)
        scores[compound_id] = -float(best)

    enrichment = evaluate_enrichment(
        scores,
        active_ids,
        cutoff=args.cutoff,
        permutations=args.permutations,
        seed=args.seed,
        score_basis="vina",
    )
    enrichment.update(
        {
            "target": args.target,
            "gene": args.gene,
            "chembl_target": target,
            "actives": len(actives),
            "decoys": len(decoys),
            "attempted": len(prepared),
            "docked": len(scores),
            "docked_fraction": round(len(scores) / len(prepared), 4) if prepared else 0.0,
            "decoy_summary": summarize_selection(selection),
            "top_compounds": sorted(scores, key=lambda key: (-scores[key], key))[:10],
            "raw_vina_scores": dict(sorted(raw_scores.items(), key=lambda kv: kv[1])[:10]),
        }
    )

    output = args.output_dir / f"publication_docking_{args.gene}.json"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(enrichment, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    observed = {
        "auc": float(enrichment["auc"]),
        "ef_1pct": float(enrichment["enrichment_factors"]["ef_1pct"]),
        "docked_fraction": float(enrichment["docked_fraction"]),
    }
    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"{args.gene} docking with {len(actives)} ChEMBL actives and {len(decoys)} matched "
            f"decoys: AUC {observed['auc']:.3f}, EF1% {observed['ef_1pct']:.2f}, "
            f"{len(scores)}/{len(prepared)} docked."
        ),
        artifacts=[artifact_ref(_portable_path(output), "publication-grade docking enrichment")],
        limitations=[
            "ChEMBL actives mix assay contexts.",
            "Matched decoys are not guaranteed non-binders.",
            "The grid derives from one co-crystallized ligand.",
        ],
    )

    enrichment["results_path"] = str(_portable_path(output))
    enrichment["claim"] = {
        "status": record.status,
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
    }
    return enrichment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gene", default="IRAK4")
    parser.add_argument("--target", default="IRAK4", help="target id from targets_config")
    parser.add_argument("--max-actives", type=int, default=25)
    parser.add_argument("--max-ic50-nm", type=float, default=100.0)
    parser.add_argument("--decoys-per-active", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cutoff", type=int, default=10)
    parser.add_argument("--permutations", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--offline", action="store_true", help="use cached ChEMBL data only")
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
