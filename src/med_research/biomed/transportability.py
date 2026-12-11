"""Causal transportability drill with known ground truth.

NosoVolution lighthouse 4, as pre-registered in
``hyp_nv_causal_transportability``. A source population is simulated with a
known structural outcome model and confounding; a target population has a
different covariate distribution, possibly outside the source's support. The
question is whether transporting the source estimate beats naively applying
the source average effect to the target -- and whether a positivity diagnostic
warns when extrapolation is happening.

The estimator is deliberately realistic: the outcome model is *fitted* on the
source sample (OLS on ``[1, A, X, A*X]``), never given the true coefficients.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "Population",
    "fit_source_model",
    "naive_source_ate",
    "positivity_violated",
    "predict_target_ate",
    "simulate_population",
    "true_target_ate",
]


@dataclass(frozen=True)
class Population:
    """Observed samples: covariates, treatment, outcome."""

    x: np.ndarray
    a: np.ndarray
    y: np.ndarray


def simulate_population(
    n: int,
    *,
    shift: float = 0.0,
    seed: int = 0,
    effect: float = 2.0,
    interaction: float = 0.5,
    x_slope: float = 1.5,
) -> Population:
    """Simulate ``n`` samples with ``X ~ N(shift, 1)``.

    Treatment is confounded (``P(A=1) = logistic(0.5 * X)``) and the outcome is
    ``Y = effect*A + x_slope*X + interaction*A*X + noise``. With
    ``interaction != 0`` the treatment effect depends on ``X``, so the target
    ATE changes with the covariate distribution.
    """
    rng = np.random.default_rng(seed)
    x = rng.normal(shift, 1.0, n)
    p_treat = 1.0 / (1.0 + np.exp(-0.5 * x))
    a = (rng.random(n) < p_treat).astype(float)
    noise = rng.normal(0.0, 0.5, n)
    y = effect * a + x_slope * x + interaction * a * x + noise
    return Population(x=x, a=a, y=y)


def true_target_ate(shift: float, *, effect: float = 2.0, interaction: float = 0.5) -> float:
    """Analytic target ATE: ``effect + interaction * E[X]``."""
    return effect + interaction * shift


def fit_source_model(population: Population) -> np.ndarray:
    """OLS coefficients for ``[1, A, X, A*X]`` fitted on the source sample."""
    design = np.column_stack(
        [
            np.ones_like(population.a),
            population.a,
            population.x,
            population.a * population.x,
        ]
    )
    coefficients, *_ = np.linalg.lstsq(design, population.y, rcond=None)
    return np.asarray(coefficients)


def predict_target_ate(coefficients: np.ndarray, target_x: np.ndarray) -> float:
    """G-computation: average the fitted treatment effect over the target X."""
    effect_at_x = coefficients[1] + coefficients[3] * target_x
    return float(np.mean(effect_at_x))


def naive_source_ate(population: Population) -> float:
    """Naive extrapolation: the source-population average effect, applied as-is."""
    coefficients = fit_source_model(population)
    return float(coefficients[1] + coefficients[3] * float(np.mean(population.x)))


def positivity_violated(
    source_x: np.ndarray,
    target_x: np.ndarray,
    *,
    tolerance: float = 0.05,
) -> bool:
    """Flag when more than ``tolerance`` of the target lies outside source support."""
    lower, upper = float(np.min(source_x)), float(np.max(source_x))
    outside = float(np.mean((target_x < lower) | (target_x > upper)))
    return outside > tolerance
