"""Unit tests for evidence-quality calibration (NV-3)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from med_research.biomed.evidence_calibration import (
    ADJUDICATED_SCORES,
    DESIGN_ORDER,
    build_benchmark,
    calibration_metrics,
    heuristic_score,
)
from med_research.biomed.evidence_quality import EvidenceQuality

pytestmark = pytest.mark.unit


def test_all_unknown_quality_matches_the_contract_baseline():
    assert heuristic_score(EvidenceQuality()) == 0.6


def test_benchmark_is_deterministic_and_complete():
    first = build_benchmark(cases_per_design=10, seed=4)
    second = build_benchmark(cases_per_design=10, seed=4)
    assert [case.case_id for case in first] == [case.case_id for case in second]
    assert [case.score for case in first] == [case.score for case in second]
    assert len(first) == 10 * len(DESIGN_ORDER)


def test_metrics_on_the_default_benchmark_are_bounded():
    cases = build_benchmark()
    metrics = calibration_metrics(cases)
    assert metrics.cases == 200
    assert 0.0 <= metrics.overconfidence_fraction <= 1.0
    assert 0.0 <= metrics.discrimination_auc <= 1.0
    assert 0.0 <= metrics.mean_absolute_calibration_error <= 1.0
    assert set(metrics.per_design) == set(DESIGN_ORDER)
    assert set(metrics.as_observed()) == {
        "overconfidence_fraction",
        "discrimination_auc",
        "mean_absolute_calibration_error",
    }


def test_perfect_calibration_scores_zero_error_and_full_discrimination():
    cases = [replace(case, score=case.adjudicated) for case in build_benchmark()]
    metrics = calibration_metrics(cases)
    assert metrics.overconfidence_fraction == 0.0
    assert metrics.mean_absolute_calibration_error == 0.0
    assert metrics.discrimination_auc == 1.0


def test_overconfident_scores_raise_the_overconfidence_fraction():
    cases = [replace(case, score=1.0) for case in build_benchmark()]
    metrics = calibration_metrics(cases)
    assert metrics.overconfidence_fraction > 0.5
    assert metrics.mean_absolute_calibration_error > 0.2


def test_constant_scores_have_chance_discrimination():
    cases = [replace(case, score=0.5) for case in build_benchmark()]
    assert calibration_metrics(cases).discrimination_auc == 0.5


def test_empty_benchmark_is_rejected():
    with pytest.raises(ValueError, match="at least one case"):
        calibration_metrics([])


def test_adjudicated_order_matches_design_strength():
    assert (
        ADJUDICATED_SCORES["regulatory_label"]
        > ADJUDICATED_SCORES["preprint"]
        > ADJUDICATED_SCORES["case_report"]
    )
