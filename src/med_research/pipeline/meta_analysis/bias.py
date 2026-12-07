"""Small-study effects and publication-bias diagnostics for meta-analysis.

Funnel-plot asymmetry is tested with Egger's weighted regression and Begg's
rank correlation. The trim-and-fill procedure estimates how many studies may
be missing and reports an adjusted pooled effect. PET-PEESE is a
regression-based bias correction, and Rosenthal's fail-safe N quantifies how
many null studies would be needed to overturn a significant result.

These diagnostics are exploratory: with few studies they have little power
and can be misleading. They inform, they do not prove, the absence of bias.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

import numpy as np
from scipy import stats

from med_research.pipeline.meta_analysis.estimators import (
    Tau2Method,
    _prepare,
    random_effects,
)


class EggerResult(TypedDict, total=False):
    """Egger's regression test for funnel-plot asymmetry."""

    available: bool
    reason: str
    k: int
    intercept: float
    se: float
    t: float
    pval: float
    slope: float
    slope_se: float
    slope_pval: float


class BeggResult(TypedDict, total=False):
    """Begg's rank-correlation test."""

    available: bool
    reason: str
    k: int
    tau: float
    pval: float


class TrimFillResult(TypedDict, total=False):
    """Trim-and-fill estimate of missing studies and the adjusted effect."""

    available: bool
    reason: str
    side: str
    n_filled: int
    estimate: float
    se: float
    pval: float
    ci_lower: float
    ci_upper: float
    tau2: float


class PetPeeseResult(TypedDict, total=False):
    """PET-PEESE bias-corrected estimates."""

    available: bool
    reason: str
    k: int
    pet: dict[str, float]
    peese: dict[str, float]
    conditional_method: str
    conditional_estimate: float


def egger_test(yi: Sequence[float], vi: Sequence[float]) -> EggerResult:
    """Egger's regression test for funnel-plot asymmetry.

    Fits ``yi = intercept + slope * se_i`` by weighted least squares with
    weights ``1 / vi`` and tests the intercept with a t distribution on
    ``k - 2`` degrees of freedom. A non-zero intercept suggests that small
    studies report systematically different effects.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return {"available": False, "reason": "Egger's test needs at least three studies", "k": k}

    se = np.sqrt(v)
    design = np.column_stack([np.ones(k), se])
    weights = 1.0 / v
    weighted_design = design * weights[:, None]
    xtwx = design.T @ weighted_design
    xtwy = design.T @ (weights * y)
    beta = np.linalg.solve(xtwx, xtwy)
    residuals = y - design @ beta
    sigma2 = float(np.sum(weights * residuals**2) / (k - 2))
    covariance = sigma2 * np.linalg.inv(xtwx)
    intercept_se = float(np.sqrt(max(covariance[0, 0], 0.0)))
    slope_se = float(np.sqrt(max(covariance[1, 1], 0.0)))
    if intercept_se <= 0:
        return {"available": False, "reason": "Egger's test is degenerate", "k": k}
    t_value = float(beta[0] / intercept_se)
    return {
        "available": True,
        "k": k,
        "intercept": float(beta[0]),
        "se": intercept_se,
        "t": t_value,
        "pval": float(2 * stats.t.sf(abs(t_value), k - 2)),
        "slope": float(beta[1]),
        "slope_se": slope_se,
        "slope_pval": float(2 * stats.t.sf(abs(float(beta[1] / slope_se)), k - 2))
        if slope_se > 0
        else float("nan"),
    }


def begg_test(yi: Sequence[float], vi: Sequence[float]) -> BeggResult:
    """Begg's rank-correlation test between standardized effects and variances.

    Uses Kendall's tau between ``(yi - mu) / se_i`` (with ``mu`` the fixed-
    effect estimate) and ``vi``. Requires at least three studies and
    non-constant variances.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return {"available": False, "reason": "Begg's test needs at least three studies", "k": k}
    if float(np.ptp(v)) == 0:
        return {"available": False, "reason": "Begg's test needs varying variances", "k": k}

    weights = 1.0 / v
    mean = float(np.sum(weights * y) / np.sum(weights))
    standardized = (y - mean) / np.sqrt(v)
    tau, pval = stats.kendalltau(standardized, v)
    if not np.isfinite(tau):
        return {"available": False, "reason": "Begg's test is degenerate", "k": k}
    return {
        "available": True,
        "k": k,
        "tau": float(tau),
        "pval": float(pval),
    }


def _pool(y: np.ndarray, v: np.ndarray, tau2_method: Tau2Method) -> tuple[float, float]:
    estimate = random_effects(y, v, tau2_method=tau2_method, hksj=False)
    return float(estimate["estimate"]), float(estimate.get("tau2", 0.0))


def trim_and_fill(
    yi: Sequence[float],
    vi: Sequence[float],
    *,
    tau2_method: Tau2Method = "reml",
    side: str = "auto",
    max_iter: int = 100,
) -> TrimFillResult:
    """Trim-and-fill estimate of missing studies (Duval-Tweedie L0).

    The L0 estimator counts the excess of studies on one side of the pooled
    center. The procedure removes the most extreme studies, re-estimates the
    center and repeats until the count stabilizes (bounded by ``max_iter``),
    then fills mirrored studies on the opposite side and re-pools. ``side``
    may be ``"auto"``, ``"left"`` or ``"right"``.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return {
            "available": False,
            "reason": "trim-and-fill needs at least three studies",
        }
    if side not in {"auto", "left", "right"}:
        raise ValueError("side must be 'auto', 'left' or 'right'")

    estimate, tau2 = _pool(y, v, tau2_method)
    n_filled = 0
    resolved_side = side
    for _ in range(max_iter):
        residual = y - estimate
        if side == "auto":
            resolved_side = (
                "right" if float(np.sum(residual > 0)) >= float(np.sum(residual < 0)) else "left"
            )
        signed = residual if resolved_side == "right" else -residual
        ranks = stats.rankdata(np.abs(signed))
        positive = signed > 0
        if not positive.any():
            n_missing = 0
        else:
            t_n = float(np.sum(ranks[positive]))
            l0 = (4 * t_n - k * (k + 1)) / (2 * k - 1)
            n_missing = max(0, int(round(l0)))
        if n_missing == n_filled:
            break
        n_filled = n_missing
        if n_filled == 0:
            estimate, tau2 = _pool(y, v, tau2_method)
            continue
        candidates = np.flatnonzero(signed > 0)
        if candidates.size == 0:
            break
        order = candidates[np.argsort(np.abs(signed[candidates]), kind="stable")[::-1][:n_filled]]
        keep = np.ones(k, dtype=bool)
        keep[order] = False
        if not keep.any():
            break
        estimate, tau2 = _pool(y[keep], v[keep], tau2_method)

    if n_filled == 0:
        filled = random_effects(y, v, tau2_method=tau2_method, hksj=False)
        return {
            "available": True,
            "side": resolved_side,
            "n_filled": 0,
            "estimate": float(filled["estimate"]),
            "se": float(filled["se"]),
            "pval": float(filled["pval"]),
            "ci_lower": float(filled["ci_lower"]),
            "ci_upper": float(filled["ci_upper"]),
            "tau2": float(filled.get("tau2", 0.0)),
        }

    residual = y - estimate
    signed = residual if resolved_side == "right" else -residual
    candidates = np.flatnonzero(signed > 0)
    order = candidates[np.argsort(np.abs(signed[candidates]), kind="stable")[::-1][:n_filled]]
    filled_y = np.concatenate([y, 2 * estimate - y[order]])
    filled_v = np.concatenate([v, v[order]])
    filled = random_effects(filled_y, filled_v, tau2_method=tau2_method, hksj=False)
    return {
        "available": True,
        "side": resolved_side,
        "n_filled": n_filled,
        "estimate": float(filled["estimate"]),
        "se": float(filled["se"]),
        "pval": float(filled["pval"]),
        "ci_lower": float(filled["ci_lower"]),
        "ci_upper": float(filled["ci_upper"]),
        "tau2": float(filled.get("tau2", 0.0)),
    }


def _weighted_line(y: np.ndarray, v: np.ndarray, predictor: np.ndarray) -> dict[str, float]:
    k = int(y.size)
    design = np.column_stack([np.ones(k), predictor])
    weights = 1.0 / v
    xtwx = design.T @ (design * weights[:, None])
    beta = np.linalg.solve(xtwx, design.T @ (weights * y))
    residuals = y - design @ beta
    sigma2 = float(np.sum(weights * residuals**2) / (k - 2))
    covariance = sigma2 * np.linalg.inv(xtwx)
    se = float(np.sqrt(max(covariance[0, 0], 0.0)))
    t_value = float(beta[0] / se) if se > 0 else float("nan")
    return {
        "estimate": float(beta[0]),
        "se": se,
        "t": t_value,
        "pval": float(2 * stats.t.sf(abs(t_value), k - 2)) if se > 0 else float("nan"),
    }


def pet_peese(yi: Sequence[float], vi: Sequence[float]) -> PetPeeseResult:
    """Precision-effect test and precision-effect estimate with SE.

    PET regresses the effect on its standard error (weighted by ``1 / vi``);
    its intercept is a bias-corrected estimate. PEESE regresses on the
    variance instead. Following the usual rule, PET is used when its
    intercept is significant at 0.05, PEESE otherwise.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return {"available": False, "reason": "PET-PEESE needs at least three studies", "k": k}
    pet = _weighted_line(y, v, np.sqrt(v))
    peese = _weighted_line(y, v, v)
    use_pet = pet["pval"] < 0.05
    return {
        "available": True,
        "k": k,
        "pet": pet,
        "peese": peese,
        "conditional_method": "pet" if use_pet else "peese",
        "conditional_estimate": pet["estimate"] if use_pet else peese["estimate"],
    }


def fail_safe_n(yi: Sequence[float], se: Sequence[float], *, alpha: float = 0.05) -> int:
    """Rosenthal's fail-safe N: null studies needed to make the result non-significant.

    Uses the one-sided critical value ``z_{1 - alpha}`` and
    ``N = (sum(z_i) / z_crit)^2 - k``, clamped at zero.
    """

    y = np.asarray(yi, dtype=float)
    s = np.asarray(se, dtype=float)
    if y.ndim != 1 or y.size != s.size or y.size == 0:
        raise ValueError("yi and se must be one-dimensional and the same length")
    if not np.all(np.isfinite(y)) or not np.all(np.isfinite(s)) or np.any(s <= 0):
        raise ValueError("effects and standard errors must be finite with positive SEs")
    if not 0 < alpha < 1:
        raise ValueError("alpha must lie strictly between 0 and 1")
    z_critical = float(stats.norm.ppf(1 - alpha))
    total_z = float(np.sum(y / s))
    return max(0, int(round((total_z / z_critical) ** 2 - y.size)))
