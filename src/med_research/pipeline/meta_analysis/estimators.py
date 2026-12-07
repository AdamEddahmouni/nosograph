"""Pooling and heterogeneity estimators for meta-analysis.

The engine works on study-level effects ``yi`` and sampling variances ``vi``.
It provides:

* Fixed-effect (inverse-variance) pooling.
* Cochran's Q, I-squared, H-squared and a test-based I-squared interval.
* Four between-study variance estimators: DerSimonian-Laird (``dl``), Paule-
  Mandel (``pm``), maximum likelihood (``ml``) and restricted maximum
  likelihood (``reml``).
* Random-effects pooling with a Wald or Hartung-Knapp-Sidik-Jonkman (HKSJ)
  confidence interval and an optional prediction interval.

All estimates are returned as plain JSON-serializable dictionaries.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal, TypedDict

import numpy as np
from scipy import optimize, stats

Tau2Method = Literal["dl", "pm", "ml", "reml"]


class MetaEstimate(TypedDict, total=False):
    """One pooled effect estimate and its inference."""

    method: str
    k: int
    estimate: float
    se: float
    statistic: float
    pval: float
    ci_lower: float
    ci_upper: float
    level: float
    ci_method: str
    df: int | None
    tau2: float
    tau2_method: str


class HeterogeneityResult(TypedDict, total=False):
    """Between-study heterogeneity statistics."""

    q: float
    df: int
    pval: float
    i_squared: float
    h_squared: float
    i_squared_ci_lower: float
    i_squared_ci_upper: float


def _prepare(yi: Sequence[float], vi: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    """Validate effect/variance inputs and return aligned float arrays."""

    y = np.asarray(yi, dtype=float)
    v = np.asarray(vi, dtype=float)
    if y.ndim != 1 or v.ndim != 1 or y.size != v.size:
        raise ValueError("yi and vi must be one-dimensional and the same length")
    if y.size == 0:
        raise ValueError("at least one study is required")
    if not np.all(np.isfinite(y)):
        raise ValueError("effects must be finite")
    if not np.all(np.isfinite(v)) or np.any(v <= 0):
        raise ValueError("variances must be finite and positive")
    return y, v


def _z_critical(level: float) -> float:
    if not 0 < level < 1:
        raise ValueError("level must lie strictly between 0 and 1")
    return float(stats.norm.ppf(0.5 + level / 2))


def fixed_effect(yi: Sequence[float], vi: Sequence[float], *, level: float = 0.95) -> MetaEstimate:
    """Pool effects under the fixed-effect (common-effect) model."""

    y, v = _prepare(yi, vi)
    weights = 1.0 / v
    total = float(np.sum(weights))
    estimate = float(np.sum(weights * y) / total)
    se = math.sqrt(1.0 / total)
    z = estimate / se
    z_critical = _z_critical(level)
    return {
        "method": "fixed",
        "k": int(y.size),
        "estimate": estimate,
        "se": se,
        "statistic": z,
        "pval": float(2 * stats.norm.sf(abs(z))),
        "ci_lower": estimate - z_critical * se,
        "ci_upper": estimate + z_critical * se,
        "level": level,
        "ci_method": "wald",
        "df": None,
    }


def _q_at(tau2: float, y: np.ndarray, v: np.ndarray) -> float:
    weights = 1.0 / (v + tau2)
    mean = float(np.sum(weights * y) / np.sum(weights))
    return float(np.sum(weights * (y - mean) ** 2))


def heterogeneity(
    yi: Sequence[float], vi: Sequence[float], *, level: float = 0.95
) -> HeterogeneityResult:
    """Cochran's Q with I-squared, H-squared and a test-based I-squared interval."""

    y, v = _prepare(yi, vi)
    if y.size < 2:
        raise ValueError("at least two studies are required for heterogeneity statistics")
    _z_critical(level)

    q = _q_at(0.0, y, v)
    df = int(y.size - 1)
    pval = float(stats.chi2.sf(q, df))
    i_squared = max(0.0, (q - df) / q) if q > 0 else 0.0
    h_squared = q / df if df else 0.0
    alpha = 1 - level
    chi_lower = float(stats.chi2.ppf(alpha / 2, df))
    chi_upper = float(stats.chi2.ppf(1 - alpha / 2, df))
    i_lower = max(0.0, (q - chi_upper) / q) if q > 0 else 0.0
    i_upper = min(1.0, max(0.0, (q - chi_lower) / q)) if q > 0 else 0.0
    return {
        "q": q,
        "df": df,
        "pval": pval,
        "i_squared": min(1.0, i_squared),
        "h_squared": h_squared,
        "i_squared_ci_lower": min(1.0, i_lower),
        "i_squared_ci_upper": i_upper,
    }


def tau2_dersimonian_laird(yi: Sequence[float], vi: Sequence[float]) -> float:
    """DerSimonian-Laird moment estimator of the between-study variance."""

    y, v = _prepare(yi, vi)
    if y.size < 2:
        return 0.0
    weights = 1.0 / v
    q = _q_at(0.0, y, v)
    df = y.size - 1
    denominator = float(np.sum(weights) - np.sum(weights**2) / np.sum(weights))
    if denominator <= 0:
        return 0.0
    return max(0.0, (q - df) / denominator)


def _tau2_upper_bound(y: np.ndarray, v: np.ndarray) -> float:
    """Smallest power-of-two bound where Q is below its null expectation."""

    target = max(1.0, float(y.size - 1))
    upper = max(float(np.max(v)), 1.0)
    for _ in range(60):
        if _q_at(upper, y, v) <= target:
            return upper
        upper *= 2.0
    return upper


def tau2_paule_mandel(yi: Sequence[float], vi: Sequence[float]) -> float:
    """Paule-Mandel estimator: the tau-squared where Q equals its df."""

    y, v = _prepare(yi, vi)
    if y.size < 2 or _q_at(0.0, y, v) <= y.size - 1:
        return 0.0
    upper = _tau2_upper_bound(y, v)
    if _q_at(upper, y, v) > y.size - 1:
        return 0.0
    root = optimize.brentq(
        lambda tau2: _q_at(tau2, y, v) - (y.size - 1), 0.0, upper, xtol=1e-12, maxiter=200
    )
    return max(0.0, float(root))


def _neg_loglik(tau2: float, y: np.ndarray, v: np.ndarray) -> float:
    weights = 1.0 / (v + tau2)
    total = float(np.sum(weights))
    mean = float(np.sum(weights * y) / total)
    return 0.5 * (float(np.sum(np.log(v + tau2))) + float(np.sum(weights * (y - mean) ** 2)))


def _neg_reml_loglik(tau2: float, y: np.ndarray, v: np.ndarray) -> float:
    weights = 1.0 / (v + tau2)
    total = float(np.sum(weights))
    mean = float(np.sum(weights * y) / total)
    return 0.5 * (
        float(np.sum(np.log(v + tau2))) + math.log(total) + float(np.sum(weights * (y - mean) ** 2))
    )


def _maximize_tau2(y: np.ndarray, v: np.ndarray, objective) -> float:
    if y.size < 2:
        return 0.0
    upper = _tau2_upper_bound(y, v)
    result = optimize.minimize_scalar(
        lambda tau2: objective(float(tau2), y, v),
        bounds=(0.0, upper),
        method="bounded",
        options={"xatol": 1e-10, "maxiter": 200},
    )
    if not result.success or not math.isfinite(float(result.x)):
        return 0.0
    value = max(0.0, float(result.x))
    return 0.0 if value < 1e-8 else value


def tau2_ml(yi: Sequence[float], vi: Sequence[float]) -> float:
    """Maximum-likelihood estimator of the between-study variance."""

    y, v = _prepare(yi, vi)
    return _maximize_tau2(y, v, _neg_loglik)


def tau2_reml(yi: Sequence[float], vi: Sequence[float]) -> float:
    """Restricted maximum-likelihood estimator of the between-study variance."""

    y, v = _prepare(yi, vi)
    return _maximize_tau2(y, v, _neg_reml_loglik)


_TAU2_ESTIMATORS = {
    "dl": tau2_dersimonian_laird,
    "pm": tau2_paule_mandel,
    "ml": tau2_ml,
    "reml": tau2_reml,
}


def estimate_tau2(
    yi: Sequence[float], vi: Sequence[float], *, method: Tau2Method = "reml"
) -> float:
    """Dispatch to one between-study variance estimator.

    Raises:
        ValueError: ``method`` is not one of ``dl``, ``pm``, ``ml`` or ``reml``.
    """

    key = str(method).strip().lower()
    if key not in _TAU2_ESTIMATORS:
        raise ValueError(f"Unknown tau-squared estimator: {method!r}")
    return _TAU2_ESTIMATORS[key](yi, vi)


def prediction_interval(
    estimate: float,
    se: float,
    tau2: float,
    k: int,
    *,
    level: float = 0.95,
) -> dict[str, float | int | bool | str]:
    """Higgins-style prediction interval for a future study's effect.

    Uses a t distribution with ``k - 2`` degrees of freedom and the
    approximate standard error ``sqrt(tau2 + se^2)``. Requires at least
    three studies.
    """

    _z_critical(level)
    if k < 3:
        return {
            "available": False,
            "reason": "a prediction interval needs at least three studies",
        }
    t_critical = float(stats.t.ppf(0.5 + level / 2, k - 2))
    half_width = t_critical * math.sqrt(max(0.0, tau2) + se**2)
    return {
        "available": True,
        "level": level,
        "df": k - 2,
        "lower": estimate - half_width,
        "upper": estimate + half_width,
    }


def random_effects(
    yi: Sequence[float],
    vi: Sequence[float],
    *,
    tau2_method: Tau2Method = "reml",
    hksj: bool = True,
    level: float = 0.95,
) -> MetaEstimate:
    """Pool effects under the random-effects model.

    With ``hksj=True`` (and at least two studies) the standard error is the
    Hartung-Knapp-Sidik-Jonkman estimator
    ``sqrt(sum(w (y - mu)^2) / ((k - 1) sum(w)))`` and inference uses a t
    distribution with ``k - 1`` degrees of freedom; otherwise a Wald normal
    interval is used.
    """

    y, v = _prepare(yi, vi)
    _z_critical(level)
    tau2 = estimate_tau2(y, v, method=tau2_method)
    weights = 1.0 / (v + tau2)
    total = float(np.sum(weights))
    estimate = float(np.sum(weights * y) / total)
    se_wald = math.sqrt(1.0 / total)
    k = int(y.size)

    result: MetaEstimate = {
        "method": "random",
        "k": k,
        "estimate": estimate,
        "se": se_wald,
        "statistic": estimate / se_wald,
        "pval": float(2 * stats.norm.sf(abs(estimate / se_wald))),
        "ci_lower": estimate - _z_critical(level) * se_wald,
        "ci_upper": estimate + _z_critical(level) * se_wald,
        "level": level,
        "ci_method": "wald",
        "df": None,
        "tau2": tau2,
        "tau2_method": str(tau2_method).strip().lower(),
    }

    if hksj and k >= 2:
        se_hksj = math.sqrt(float(np.sum(weights * (y - estimate) ** 2)) / ((k - 1) * total))
        if se_hksj > 0 and math.isfinite(se_hksj):
            df = k - 1
            t_critical = float(stats.t.ppf(0.5 + level / 2, df))
            statistic = estimate / se_hksj
            result.update(
                {
                    "se": se_hksj,
                    "statistic": statistic,
                    "pval": float(2 * stats.t.sf(abs(statistic), df)),
                    "ci_lower": estimate - t_critical * se_hksj,
                    "ci_upper": estimate + t_critical * se_hksj,
                    "ci_method": "hksj",
                    "df": df,
                }
            )
    return result
