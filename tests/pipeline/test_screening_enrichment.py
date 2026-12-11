"""Unit tests for the screening decoy-enrichment evaluation."""

from __future__ import annotations

import pytest

from med_research.pipeline.virtual_screening.enrichment import (
    enrichment_factor,
    evaluate_enrichment,
)

pytestmark = pytest.mark.unit


def test_enrichment_factor_perfect_separation():
    scores = {"a": 10.0, "b": 9.0, "c": 1.0, "d": 0.0}
    assert enrichment_factor(scores, {"a", "b"}, 0.5) == pytest.approx(2.0)


def test_enrichment_factor_all_actives_is_one():
    scores = {"a": 1.0, "b": 1.0, "c": 1.0, "d": 1.0}
    assert enrichment_factor(scores, set(scores), 0.5) == pytest.approx(1.0)


def test_enrichment_factor_low_ranked_active_is_zero():
    scores = {"a": 3.0, "b": 2.0, "c": 1.0, "d": 0.0}
    assert enrichment_factor(scores, {"d"}, 0.25) == 0.0


def test_enrichment_factor_requires_known_actives():
    assert enrichment_factor({"a": 1.0}, {"missing"}, 0.5) == 0.0
    with pytest.raises(ValueError):
        enrichment_factor({"a": 1.0}, {"a"}, 0.0)


def test_evaluate_enrichment_planted_signal():
    scores = {f"d{i}": float(i) for i in range(100)}
    actives = {"d99", "d98", "d97", "d96", "d95"}
    report = evaluate_enrichment(
        scores, actives, cutoff=5, permutations=200, seed=0, score_basis="unit-test"
    )
    assert report["score_basis"] == "unit-test"
    assert report["auc"] == 1.0
    assert report["auc_p_value"] <= 0.05
    assert report["enrichment_factors"]["ef_5pct"] > 1.0
    assert report["precision_at_cutoff"] == 1.0
    assert report["random_auc"] == 0.5


def test_evaluate_enrichment_null_library():
    scores = {f"d{i}": 0.0 for i in range(50)}
    report = evaluate_enrichment(scores, {"d0", "d1"}, permutations=50, seed=0)
    # All scores tie, so the AUC is exactly the chance value; EF at a cut is
    # decided by the deterministic id tie-break and is not asserted here.
    assert report["auc"] == 0.5
    assert report["n_actives"] == 2


def test_evaluate_enrichment_is_deterministic():
    scores = {f"d{i}": float(i % 7) for i in range(30)}
    first = evaluate_enrichment(scores, {"d1", "d5"}, permutations=100, seed=3)
    second = evaluate_enrichment(scores, {"d1", "d5"}, permutations=100, seed=3)
    assert first == second
