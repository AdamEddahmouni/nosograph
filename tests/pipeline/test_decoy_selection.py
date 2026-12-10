"""Unit tests for property-matched decoy selection."""

from __future__ import annotations

import pytest

from med_research.pipeline.virtual_screening.decoy_selection import (
    PROPERTY_TOLERANCES,
    molecule_properties,
    select_property_matched_decoys,
    summarize_selection,
)

pytestmark = pytest.mark.unit

ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O"
ASPIRIN_METHYL_ESTER = "CC(=O)Oc1ccccc1C(=O)OC"  # near-analogue: must be rejected
IBUPROFEN = "CC(C)Cc1ccc(cc1)C(C)C(=O)O"
PARACETAMOL = "CC(=O)Nc1ccc(O)cc1"
CAFFEINE = "Cn1cnc2c1c(=O)n(C)c(=O)n2C"
GLUCOSE = "OC[C@H]1O[C@@H](O)[C@H](O)[C@@H](O)[C@@H]1O"


def test_molecule_properties_shape_and_invalid():
    props = molecule_properties(ASPIRIN)
    assert props is not None
    assert set(props) == {"mw", "logp", "hbd", "hba", "rotb", "tpsa"}
    assert props["mw"] == pytest.approx(180.16, abs=0.5)
    assert molecule_properties("not-a-smiles") is None


def test_near_analogue_of_an_active_is_rejected():
    selection = select_property_matched_decoys(
        actives={"active": ASPIRIN},
        pool={"analogue": ASPIRIN_METHYL_ESTER, "ibuprofen": IBUPROFEN},
        per_active=5,
    )
    chosen = selection["active"]
    assert "analogue" not in chosen


def test_property_mismatch_is_rejected():
    selection = select_property_matched_decoys(
        actives={"active": CAFFEINE},
        pool={"glucose": GLUCOSE},
        per_active=5,
    )
    assert selection["active"] == []


def test_decoys_are_exclusive_across_actives():
    actives = {"a1": ASPIRIN, "a2": PARACETAMOL}
    pool = {f"p{i}": smi for i, smi in enumerate([IBUPROFEN, CAFFEINE, GLUCOSE])}
    selection = select_property_matched_decoys(actives=actives, pool=pool, per_active=5)
    flat = [decoy for decoys in selection.values() for decoy in decoys]
    assert len(flat) == len(set(flat))


def test_selection_is_deterministic_and_respects_per_active():
    actives = {"a1": ASPIRIN}
    pool = {f"p{i}": smi for i, smi in enumerate([IBUPROFEN, PARACETAMOL, CAFFEINE])}
    first = select_property_matched_decoys(actives=actives, pool=pool, per_active=2)
    second = select_property_matched_decoys(actives=actives, pool=pool, per_active=2)
    assert first == second
    assert len(first["a1"]) <= 2


def test_invalid_actives_are_skipped():
    selection = select_property_matched_decoys(
        actives={"bad": "not-a-smiles", "good": ASPIRIN}, pool={"x": IBUPROFEN}
    )
    assert "bad" not in selection
    assert "good" in selection


def test_tolerances_are_documented_constants():
    assert PROPERTY_TOLERANCES["mw"] == 0.15
    assert PROPERTY_TOLERANCES["logp"] == 0.7


def test_summary_counts():
    summary = summarize_selection({"a": ["x", "y"], "b": []})
    assert summary == {
        "actives": 2,
        "actives_with_decoys": 1,
        "total_decoys": 2,
        "mean_decoys_per_active": 1.0,
    }
