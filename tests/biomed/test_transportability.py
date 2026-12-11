"""Unit tests for the causal-transportability drill."""

from __future__ import annotations

import numpy as np
import pytest

from med_research.biomed.transportability import (
    fit_source_model,
    naive_source_ate,
    positivity_violated,
    predict_target_ate,
    simulate_population,
    true_target_ate,
)

pytestmark = pytest.mark.unit


def test_true_target_ate_shifts_with_interaction():
    assert true_target_ate(0.0) == pytest.approx(2.0)
    assert true_target_ate(2.0) == pytest.approx(3.0)


def test_model_recovers_truth_within_source_support():
    source = simulate_population(4000, shift=0.0, seed=1)
    target = simulate_population(2000, shift=0.2, seed=2)
    coefficients = fit_source_model(source)
    transported = predict_target_ate(coefficients, target.x)
    assert abs(transported - true_target_ate(0.2)) < 0.15


def test_naive_extrapolation_is_biased_under_large_shift():
    source = simulate_population(4000, shift=0.0, seed=1)
    naive = naive_source_ate(source)
    truth = true_target_ate(6.0)
    assert abs(naive - truth) > 1.0


def test_positivity_diagnostic_distinguishes_scenarios():
    source = simulate_population(2000, shift=0.0, seed=3)
    well_posed = simulate_population(500, shift=0.2, seed=4)
    broken = simulate_population(500, shift=6.0, seed=5)
    assert not positivity_violated(source.x, well_posed.x)
    assert positivity_violated(source.x, broken.x)


def test_simulation_is_deterministic():
    first = simulate_population(100, shift=1.0, seed=7)
    second = simulate_population(100, shift=1.0, seed=7)
    assert np.array_equal(first.x, second.x)
    assert np.array_equal(first.y, second.y)
