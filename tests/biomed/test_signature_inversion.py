"""Unit tests for signature-inversion repurposing helpers."""

from __future__ import annotations

import pytest

from med_research.biomed.signature_inversion import (
    action_direction,
    auc,
    evaluate_repurposing,
    inversion_score,
    permutation_p_value,
)

pytestmark = pytest.mark.unit

SIGNATURE = {
    "UP1": {"direction": "upregulated", "confidence": 0.9},
    "DOWN1": {"direction": "downregulated", "confidence": 0.8},
}


def test_action_direction_parsing():
    assert action_direction("Tyrosine-protein kinase JAK1 inhibitor") == -1
    assert action_direction("Glucocorticoid receptor agonist") == 1
    assert action_direction("some receptor inverse agonist") == -1
    assert action_direction("T-cell surface glycoprotein CD28 antagonist") == -1
    assert action_direction("B-lymphocyte antigen CD20 binding agent") == 0
    assert action_direction("") == 0


def test_inversion_score_inhibitor_of_up_gene_is_positive():
    assert inversion_score(["UP1"], "target inhibitor", SIGNATURE) == pytest.approx(0.9)


def test_inversion_score_inhibitor_of_down_gene_is_negative():
    assert inversion_score(["DOWN1"], "target inhibitor", SIGNATURE) == pytest.approx(-0.8)


def test_inversion_score_agonist_reverses_down_gene():
    assert inversion_score(["DOWN1"], "target agonist", SIGNATURE) == pytest.approx(0.8)


def test_inversion_score_skips_unknown_direction_and_unknown_gene():
    assert inversion_score(["UP1"], "binding agent", SIGNATURE) == 0.0
    assert inversion_score(["NOT_IN_SIGNATURE"], "inhibitor", SIGNATURE) == 0.0


def test_auc_perfect_inverted_and_tied():
    scores = {"a": 3.0, "b": 2.0, "c": 1.0, "d": 0.0}
    assert auc(scores, {"a", "b"}) == 1.0
    assert auc(scores, {"c", "d"}) == 0.0
    assert auc({"a": 1.0, "b": 1.0}, {"a"}) == 0.5
    assert auc(scores, set()) == 0.5


def test_permutation_p_value_is_small_for_separated_labels():
    scores = {f"d{i}": float(i) for i in range(20)}
    positives = {"d17", "d18", "d19"}
    p_value = permutation_p_value(scores, positives, permutations=200, seed=0)
    assert p_value <= 0.05


def test_permutation_p_value_rejects_zero_permutations():
    with pytest.raises(ValueError):
        permutation_p_value({"a": 1.0}, {"a"}, permutations=0, seed=0)


def test_evaluate_repurposing_planted_inversion():
    signatures = {
        "d1": SIGNATURE,
        "d2": {"UP2": {"direction": "upregulated", "confidence": 0.9}},
    }
    drug_profiles = {
        "A": {"targets": ["UP1"], "mechanism": "UP1 inhibitor"},
        "B": {"targets": ["DOWN1"], "mechanism": "DOWN1 agonist"},
        "C": {"targets": ["UP2"], "mechanism": "UP2 inhibitor"},
        "D": {"targets": ["UP2"], "mechanism": "UP2 agonist"},
        "E": {"targets": ["OTHER"], "mechanism": "OTHER inhibitor"},
        "F": {"targets": ["UP2"], "mechanism": "UP2 antagonist"},
    }
    indications = {"d1": {"A", "B"}, "d2": {"C", "F"}}
    result = evaluate_repurposing(
        drug_profiles, signatures, indications, permutations=100, seed=0, k=2
    )
    by_id = {row["disease_id"]: row for row in result["per_disease"]}
    assert set(by_id) == {"d1", "d2"}
    assert by_id["d1"]["auc"] == 1.0
    assert by_id["d2"]["top_drug"] in {"C", "F"}
    assert by_id["d2"]["auc"] >= 0.8
    assert result["aggregate"]["mean_auc"] >= 0.8


def test_evaluate_repurposing_skips_diseases_with_few_positives():
    result = evaluate_repurposing(
        {"A": {"targets": ["UP1"], "mechanism": "UP1 inhibitor"}},
        {"d1": SIGNATURE},
        {"d1": {"A"}},
        permutations=10,
        seed=0,
    )
    assert result["per_disease"] == []
    assert result["aggregate"]["evaluated_diseases"] == 0


def test_evaluate_repurposing_is_deterministic():
    profiles = {
        "A": {"targets": ["UP1"], "mechanism": "UP1 inhibitor"},
        "B": {"targets": ["DOWN1"], "mechanism": "DOWN1 inhibitor"},
        "C": {"targets": ["UP1"], "mechanism": "UP1 agonist"},
    }
    indications = {"d1": {"A", "B"}}
    first = evaluate_repurposing(profiles, {"d1": SIGNATURE}, indications, permutations=50)
    second = evaluate_repurposing(profiles, {"d1": SIGNATURE}, indications, permutations=50)
    assert first == second
