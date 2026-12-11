"""Unit tests for the screening decoy-enrichment evaluation."""

from __future__ import annotations

import pytest

from med_research.biomed.signature_inversion import auc
from med_research.pipeline.virtual_screening.enrichment import (
    bootstrap_auc_ci,
    cut_size,
    enrichment_factor,
    evaluate_enrichment,
    metric_power,
    top_k_precision,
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


def test_cut_size_matches_existing_rounding_and_rejects_bad_input():
    assert cut_size(250, 0.01) == 2  # round(2.5) is banker's rounding
    assert cut_size(88, 0.01) == 1
    assert cut_size(100, 0.5) == 50
    with pytest.raises(ValueError):
        cut_size(10, 0.0)
    with pytest.raises(ValueError):
        cut_size(-1, 0.5)


def test_top_k_precision_counts_actives_in_the_top_k():
    scores = {"a": 4.0, "b": 3.0, "c": 2.0, "d": 1.0}
    assert top_k_precision(scores, {"a", "c"}, 2) == 0.5
    assert top_k_precision(scores, {"a", "c"}, 4) == 0.5
    assert top_k_precision(scores, {"a"}, 0) == 0.0


def test_bootstrap_auc_ci_is_deterministic_and_brackets_the_auc():
    scores = {f"d{i}": float(i % 5) for i in range(40)}
    actives = {"d1", "d5", "d11", "d17"}
    low, high = bootstrap_auc_ci(scores, actives, resamples=200, seed=4)
    assert (low, high) == bootstrap_auc_ci(scores, actives, resamples=200, seed=4)
    assert low <= auc(scores, actives) <= high


def test_bootstrap_auc_ci_is_chance_with_one_class():
    scores = {"a": 1.0, "b": 2.0}
    assert bootstrap_auc_ci(scores, {"a", "b"}) == (0.5, 0.5)
    assert bootstrap_auc_ci(scores, set()) == (0.5, 0.5)


def test_evaluate_enrichment_flags_underpowered_factors():
    scores = {f"d{i}": float(i) for i in range(88)}
    report = evaluate_enrichment(scores, {"d87"}, permutations=20, seed=0)
    assert report["enrichment_cut_sizes"]["ef_1pct"] == 1
    assert "ef_1pct" in report["underpowered_enrichment_factors"]
    assert len(report["auc_ci95"]) == 2
    assert report["top_k_precision"] >= 0.0


def test_metric_power_shows_ef1_is_noisier_than_top_k_precision():
    power = metric_power(replicates=100, seed=0)
    assert power["ef_1pct"]["cv"] > power["precision_at_cutoff"]["cv"]
    assert power["ef_1pct"]["zero_fraction"] > 0.5
