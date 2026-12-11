"""Property-matched decoy selection for docking enrichment benchmarks.

Enrichment factors are only meaningful when decoys resemble the actives in
physicochemical properties (so docking scores reflect shape complementarity,
not size or lipophilicity) while being topologically dissimilar (so a decoy
cannot be a near-analogue of an active).

Tolerances (documented, fixed a priori):

===========  ===============================
property     window
===========  ===============================
MW           +/- 15% relative
logP         +/- 0.7
HBD, HBA     +/- 1
rot. bonds   +/- 1
TPSA         +/- 15 A^2
===========  ===============================

A candidate is rejected if its Morgan (radius 2, 2048 bits) Tanimoto
similarity to *any* active is >= ``max_tanimoto``. Decoys are globally
exclusive: a molecule selected for one active is never reused for another.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = [
    "PROPERTY_TOLERANCES",
    "molecule_properties",
    "select_property_matched_decoys",
    "summarize_selection",
]

PROPERTY_TOLERANCES: dict[str, float] = {
    "mw": 0.15,
    "logp": 0.7,
    "hbd": 1.0,
    "hba": 1.0,
    "rotb": 1.0,
    "tpsa": 15.0,
}


def _parse(smiles: str) -> Any:
    from rdkit import Chem

    if not smiles:
        return None
    return Chem.MolFromSmiles(smiles)


def molecule_properties(smiles: str) -> dict[str, float] | None:
    """RDKit descriptors used for matching; ``None`` for an unparseable SMILES."""
    mol = _parse(smiles)
    if mol is None:
        return None
    from rdkit.Chem import Crippen, Descriptors, Lipinski, rdMolDescriptors

    return {
        "mw": Descriptors.MolWt(mol),
        "logp": Crippen.MolLogP(mol),
        "hbd": float(Lipinski.NumHDonors(mol)),
        "hba": float(Lipinski.NumHAcceptors(mol)),
        "rotb": float(Lipinski.NumRotatableBonds(mol)),
        "tpsa": float(rdMolDescriptors.CalcTPSA(mol)),
    }


def _fingerprint(smiles: str) -> Any:
    from rdkit.Chem import AllChem

    mol = _parse(smiles)
    if mol is None:
        return None
    return AllChem.GetMorganFingerprintAsBitVect(mol, radius=2, nBits=2048)


def _tanimoto(left: Any, right: Any) -> float:
    from rdkit import DataStructs

    return DataStructs.TanimotoSimilarity(left, right)


def _within_tolerances(reference: Mapping[str, float], candidate: Mapping[str, float]) -> bool:
    for key, tolerance in PROPERTY_TOLERANCES.items():
        ref, cand = reference[key], candidate[key]
        if key == "mw":
            if abs(cand - ref) > tolerance * ref:
                return False
        elif abs(cand - ref) > tolerance:
            return False
    return True


def _property_distance(reference: Mapping[str, float], candidate: Mapping[str, float]) -> float:
    """Normalized distance (0 = identical properties); used only for ranking."""
    total = 0.0
    for key, tolerance in PROPERTY_TOLERANCES.items():
        scale = tolerance * reference["mw"] if key == "mw" else tolerance
        total += abs(candidate[key] - reference[key]) / scale
    return round(total, 6)


def select_property_matched_decoys(
    actives: Mapping[str, str],
    pool: Mapping[str, str],
    *,
    per_active: int = 10,
    max_tanimoto: float = 0.35,
) -> dict[str, list[str]]:
    """Assign up to ``per_active`` property-matched, topology-dissimilar decoys.

    ``actives`` and ``pool`` map compound ids to SMILES. Invalid SMILES are
    skipped. The result is deterministic (ids are processed and ranked in
    sorted order) and decoys are exclusive across actives.
    """
    if per_active < 0:
        raise ValueError("per_active must be non-negative")

    active_props: dict[str, dict[str, float]] = {}
    active_fps: dict[str, Any] = {}
    for compound_id in sorted(actives):
        props = molecule_properties(actives[compound_id])
        fingerprint = _fingerprint(actives[compound_id])
        if props is None or fingerprint is None:
            continue
        active_props[compound_id] = props
        active_fps[compound_id] = fingerprint
    if not active_props:
        return {}

    pool_props: dict[str, dict[str, float]] = {}
    for compound_id in sorted(pool):
        if compound_id in active_props:
            continue
        props = molecule_properties(pool[compound_id])
        if props is not None:
            pool_props[compound_id] = props

    selected: dict[str, list[str]] = {}
    used: set[str] = set()
    for active_id in sorted(active_props):
        reference = active_props[active_id]
        candidates: list[tuple[float, str]] = []
        for candidate_id in sorted(pool_props):
            if candidate_id in used:
                continue
            props = pool_props[candidate_id]
            if not _within_tolerances(reference, props):
                continue
            fingerprint = _fingerprint(pool[candidate_id])
            if fingerprint is None:
                continue
            if any(_tanimoto(fingerprint, other) >= max_tanimoto for other in active_fps.values()):
                continue
            candidates.append((_property_distance(reference, props), candidate_id))
        candidates.sort()
        chosen = [candidate_id for _, candidate_id in candidates[:per_active]]
        used.update(chosen)
        selected[active_id] = chosen
    return selected


def summarize_selection(selection: Mapping[str, list[str]]) -> dict[str, Any]:
    """Counts for reports and contracts."""
    total = sum(len(items) for items in selection.values())
    covered = sum(1 for items in selection.values() if items)
    return {
        "actives": len(selection),
        "actives_with_decoys": covered,
        "total_decoys": total,
        "mean_decoys_per_active": round(total / len(selection), 2) if selection else 0.0,
    }
