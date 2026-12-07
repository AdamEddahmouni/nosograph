"""Two-sample Mendelian randomization estimators.

Summary-statistics MR treats genetic variants as instrumental variables for
an exposure when estimating its causal effect on an outcome. The estimators
here are the standard toolkit used in genetic epidemiology:

* Wald ratio with delta-method standard errors.
* Inverse-variance weighted (IVW) estimate, fixed-effect or multiplicative
  random-effects, with Cochran's Q and I-squared.
* MR-Egger regression with a directional-pleiotropy intercept test.
* Weighted median with parametric-bootstrap standard errors.
* First-stage F statistics for instrument strength.
* Leave-one-out sensitivity analysis.
* ``run_mendelian_randomization`` orchestrates harmonization and every
  estimator into one deterministic, JSON-serializable report.

All estimators assume the classical instrumental-variable conditions:
relevance (the variant affects the exposure), independence (no confounders
of instrument and outcome) and exclusion restriction (no direct effect of
the variant on the outcome except through the exposure). MR results are
causal hypotheses, not clinical conclusions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from scipy import stats
from typing_extensions import TypedDict

from med_research.pipeline.mendelian_randomization.harmonize import (
    HarmonizationResult,
    PalindromicPolicy,
    harmonize_snps,
)

_Z_975 = float(stats.norm.ppf(0.975))


class MREstimate(TypedDict, total=False):
    """One estimator's point estimate and diagnostics.

    A method that cannot run (too few instruments) returns only ``method``,
    ``nsnp`` and ``error``.
    """

    method: str
    nsnp: int
    b: float
    se: float
    pval: float
    ci_lower: float
    ci_upper: float
    q: float
    q_df: int
    q_pval: float
    i_squared: float
    intercept: float
    intercept_se: float
    intercept_pval: float
    weights: str
    multiplicative: bool
    error: str


class WaldRatio(TypedDict):
    """One SNP's ratio estimate."""

    snp: str
    b: float
    se: float
    pval: float


class InstrumentStrength(TypedDict):
    """First-stage F statistics summarising instrument strength."""

    n_instruments: int
    mean_f: float
    median_f: float
    min_f: float
    n_below_10: int
    proportion_below_10: float
    weak_instrument_warning: bool


class LeaveOneOutEntry(TypedDict, total=False):
    """One leave-one-out re-estimate."""

    snp: str
    b: float
    se: float
    pval: float
    delta: float
    influential: bool


class MRResult(TypedDict, total=False):
    """Full orchestrated MR report."""

    status: str
    n_instruments: int
    harmonization: HarmonizationResult
    instruments: InstrumentStrength
    methods: dict[str, MREstimate]
    heterogeneity: dict[str, Any]
    leave_one_out: list[LeaveOneOutEntry]
    summary: dict[str, Any]


def _prepare(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Validate and convert instrument arrays to aligned float vectors."""
    arrays = tuple(np.asarray(values, dtype=float) for values in (bx, by, sx, sy))
    bx_a, by_a, sx_a, sy_a = arrays
    n = bx_a.size
    if any(arr.ndim != 1 or arr.size != n for arr in arrays):
        raise ValueError("bx, by, sx and sy must be one-dimensional and the same length")
    if n == 0:
        raise ValueError("at least one instrument is required")
    if not all(np.all(np.isfinite(arr)) for arr in arrays):
        raise ValueError("instrument data must be finite")
    if np.any(sx_a <= 0) or np.any(sy_a <= 0):
        raise ValueError("standard errors must be positive")
    if np.any(bx_a == 0):
        raise ValueError("exposure effects must be non-zero")
    return bx_a, by_a, sx_a, sy_a


def _snp_ids(n: int, snp_ids: Sequence[str] | None) -> list[str]:
    if snp_ids is None:
        return [f"snp_{index + 1}" for index in range(n)]
    ids = [str(snp) for snp in snp_ids]
    if len(ids) != n:
        raise ValueError("snp_ids must have the same length as the instrument arrays")
    return ids


def _normal_p(z: float) -> float:
    return float(2.0 * stats.norm.sf(abs(z)))


def _estimate_ci(b: float, se: float) -> tuple[float, float]:
    return b - _Z_975 * se, b + _Z_975 * se


def _weights(
    bx: np.ndarray,
    by: np.ndarray,
    sx: np.ndarray,
    sy: np.ndarray,
    kind: str,
) -> np.ndarray:
    """Return IVW weights: first-order, second-order or delta-method."""
    if kind == "first_order":
        return 1.0 / sy**2
    if kind == "second_order":
        return bx**2 / sy**2
    if kind == "delta":
        return 1.0 / (sy**2 / bx**2 + by**2 * sx**2 / bx**4)
    raise ValueError(f"Unknown IVW weighting: {kind!r}")


def wald_ratios(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
    *,
    snp_ids: Sequence[str] | None = None,
) -> list[WaldRatio]:
    """Return per-SNP causal estimates with delta-method standard errors.

    For SNP ``j`` the ratio is ``by_j / bx_j`` and its variance is
    ``sy_j^2 / bx_j^2 + by_j^2 * sx_j^2 / bx_j^4``.
    """
    bx_a, by_a, sx_a, sy_a = _prepare(bx, by, sx, sy)
    ids = _snp_ids(bx_a.size, snp_ids)
    ratios = by_a / bx_a
    ses = np.sqrt(sy_a**2 / bx_a**2 + by_a**2 * sx_a**2 / bx_a**4)
    return [
        {
            "snp": ids[index],
            "b": float(ratios[index]),
            "se": float(ses[index]),
            "pval": _normal_p(float(ratios[index] / ses[index])),
        }
        for index in range(bx_a.size)
    ]


def ivw(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
    *,
    weights: str = "delta",
    multiplicative: bool = True,
) -> MREstimate:
    """Inverse-variance weighted estimate with Cochran's Q and I-squared.

    The fixed-effect standard error is ``sqrt(1 / sum(w * bx^2))``. With
    ``multiplicative=True`` it is inflated by ``sqrt(max(1, Q / (n - 1)))``,
    which is the standard random-effects correction under heterogeneity.
    """
    bx_a, by_a, sx_a, sy_a = _prepare(bx, by, sx, sy)
    n = bx_a.size
    if n < 2:
        return {"method": "ivw", "nsnp": n, "error": "at least 2 instruments are required"}

    w = _weights(bx_a, by_a, sx_a, sy_a, weights)
    denominator = float(np.sum(w * bx_a**2))
    if denominator <= 0:
        return {"method": "ivw", "nsnp": n, "error": "instrument weights are degenerate"}

    b = float(np.sum(w * bx_a * by_a) / denominator)
    se = float(np.sqrt(1.0 / denominator))
    residuals = by_a - b * bx_a
    q = float(np.sum(w * residuals**2))
    q_df = n - 1
    q_pval = float(stats.chi2.sf(q, q_df))
    i_squared = max(0.0, (q - q_df) / q) if q > 0 else 0.0

    if multiplicative and q_df > 0:
        se *= float(np.sqrt(max(1.0, q / q_df)))

    ci_lower, ci_upper = _estimate_ci(b, se)
    return {
        "method": "ivw",
        "nsnp": n,
        "b": b,
        "se": se,
        "pval": _normal_p(b / se),
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "q": q,
        "q_df": q_df,
        "q_pval": q_pval,
        "i_squared": i_squared,
        "weights": weights,
        "multiplicative": multiplicative,
    }


def mr_egger(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
) -> MREstimate:
    """MR-Egger regression with an intercept test for directional pleiotropy.

    Instruments are first oriented to a positive exposure effect (the
    standard convention that makes the intercept equal to the average
    pleiotropic effect). The weighted regression uses ``1 / sy^2`` weights;
    when the residual standard error exceeds 1, the standard errors are
    multiplied by it (overdispersion correction). P-values use a t
    distribution with ``n - 2`` degrees of freedom.

    A slope that differs from zero is a pleiotropy-robust causal estimate;
    an intercept that differs from zero is evidence of directional
    pleiotropy (the InSIDE assumption is violated).
    """
    bx_a, by_a, sx_a, sy_a = _prepare(bx, by, sx, sy)
    n = bx_a.size
    if n < 3:
        return {"method": "mr_egger", "nsnp": n, "error": "at least 3 instruments are required"}

    signs = np.where(bx_a < 0, -1.0, 1.0)
    bx_oriented = bx_a * signs
    by_oriented = by_a * signs
    w = 1.0 / sy_a**2
    weight_sum = float(np.sum(w))
    x_bar = float(np.sum(w * bx_oriented) / weight_sum)
    y_bar = float(np.sum(w * by_oriented) / weight_sum)
    sxx = float(np.sum(w * (bx_oriented - x_bar) ** 2))
    if sxx <= 0:
        return {"method": "mr_egger", "nsnp": n, "error": "exposure effects are degenerate"}

    sxy = float(np.sum(w * (bx_oriented - x_bar) * (by_oriented - y_bar)))
    slope = sxy / sxx
    intercept = y_bar - slope * x_bar

    residuals = by_oriented - intercept - slope * bx_oriented
    residual_sigma = float(np.sqrt(np.sum(w * residuals**2) / (n - 2)))
    se_slope = float(np.sqrt(1.0 / sxx))
    se_intercept = float(np.sqrt(1.0 / weight_sum + x_bar**2 / sxx))
    if residual_sigma > 1.0:
        se_slope *= residual_sigma
        se_intercept *= residual_sigma

    df = n - 2
    slope_p = float(2.0 * stats.t.sf(abs(slope / se_slope), df))
    intercept_p = float(2.0 * stats.t.sf(abs(intercept / se_intercept), df))
    ci_lower, ci_upper = _estimate_ci(slope, se_slope)
    return {
        "method": "mr_egger",
        "nsnp": n,
        "b": slope,
        "se": se_slope,
        "pval": slope_p,
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "intercept": intercept,
        "intercept_se": se_intercept,
        "intercept_pval": intercept_p,
    }


def _weighted_median_point(ratios: np.ndarray, weights: np.ndarray) -> float:
    """Return the weighted median of ``ratios`` under ``weights``."""
    order = np.argsort(ratios, kind="stable")
    ordered_ratios = ratios[order]
    ordered_weights = np.asarray(weights, dtype=float)[order]
    total = float(np.sum(ordered_weights))
    if total <= 0:
        return float(np.median(ratios))
    cumulative = np.cumsum(ordered_weights) / total
    index = int(np.searchsorted(cumulative, 0.5, side="left"))
    return float(ordered_ratios[min(index, ordered_ratios.size - 1)])


def weighted_median(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
    *,
    nboot: int = 1000,
    seed: int = 0,
) -> MREstimate:
    """Weighted median estimator with parametric-bootstrap inference.

    Each SNP contributes the ratio ``by / bx`` with weight ``bx^2 / sy^2``.
    The point estimate is the 50% weighted quantile. When ``nboot >= 2`` the
    standard error is the standard deviation of the estimator across
    parametric bootstrap replicates that resample ``bx`` and ``by`` from
    their normal sampling distributions; the seed makes this reproducible.
    """
    bx_a, by_a, sx_a, sy_a = _prepare(bx, by, sx, sy)
    n = bx_a.size
    if n < 3:
        return {
            "method": "weighted_median",
            "nsnp": n,
            "error": "at least 3 instruments are required",
        }

    ratios = by_a / bx_a
    weights = bx_a**2 / sy_a**2
    estimate = _weighted_median_point(ratios, weights)
    result: MREstimate = {"method": "weighted_median", "nsnp": n, "b": estimate}
    if nboot < 2:
        return result

    rng = np.random.default_rng(seed)
    bootstrap = np.empty(nboot, dtype=float)
    for index in range(nboot):
        bx_boot = rng.normal(bx_a, sx_a)
        by_boot = rng.normal(by_a, sy_a)
        valid = bx_boot != 0
        if not valid.any():
            bootstrap[index] = estimate
            continue
        bootstrap[index] = _weighted_median_point(
            by_boot[valid] / bx_boot[valid],
            bx_boot[valid] ** 2 / sy_a[valid] ** 2,
        )

    se = float(np.std(bootstrap, ddof=1))
    if se <= 0 or not np.isfinite(se):
        return result
    ci_lower, ci_upper = _estimate_ci(estimate, se)
    result.update(
        {
            "se": se,
            "pval": _normal_p(estimate / se),
            "ci_lower": ci_lower,
            "ci_upper": ci_upper,
        }
    )
    return result


def instrument_strength(
    bx: Sequence[float],
    sx: Sequence[float],
) -> InstrumentStrength:
    """Summarise first-stage strength with per-instrument F statistics.

    ``F = (bx / sx)^2``. Mean F below 10 is the conventional weak-instrument
    warning threshold.
    """
    bx_a = np.asarray(bx, dtype=float)
    sx_a = np.asarray(sx, dtype=float)
    if bx_a.ndim != 1 or bx_a.size != sx_a.size:
        raise ValueError("bx and sx must be one-dimensional and the same length")
    if bx_a.size == 0:
        raise ValueError("at least one instrument is required")
    if not np.all(np.isfinite(bx_a)) or not np.all(np.isfinite(sx_a)):
        raise ValueError("instrument data must be finite")
    if np.any(sx_a <= 0):
        raise ValueError("standard errors must be positive")

    f_stats = (bx_a / sx_a) ** 2
    mean_f = float(np.mean(f_stats))
    return {
        "n_instruments": int(f_stats.size),
        "mean_f": mean_f,
        "median_f": float(np.median(f_stats)),
        "min_f": float(np.min(f_stats)),
        "n_below_10": int(np.sum(f_stats < 10)),
        "proportion_below_10": float(np.mean(f_stats < 10)),
        "weak_instrument_warning": mean_f < 10,
    }


def leave_one_out(
    bx: Sequence[float],
    by: Sequence[float],
    sx: Sequence[float],
    sy: Sequence[float],
    *,
    snp_ids: Sequence[str] | None = None,
    method: str = "ivw",
) -> list[LeaveOneOutEntry]:
    """Re-estimate after dropping each instrument once.

    An entry is flagged ``influential`` when dropping that SNP flips the sign
    of the estimate or moves it by more than 20% of the full-sample estimate.
    """
    bx_a, by_a, sx_a, sy_a = _prepare(bx, by, sx, sy)
    n = bx_a.size
    if n < 3:
        return []
    ids = _snp_ids(n, snp_ids)
    full = ivw(bx_a, by_a, sx_a, sy_a) if method == "ivw" else mr_egger(bx_a, by_a, sx_a, sy_a)
    full_b = full.get("b")

    entries: list[LeaveOneOutEntry] = []
    for index in range(n):
        keep = np.ones(n, dtype=bool)
        keep[index] = False
        if method == "ivw":
            estimate = ivw(bx_a[keep], by_a[keep], sx_a[keep], sy_a[keep])
        else:
            estimate = mr_egger(bx_a[keep], by_a[keep], sx_a[keep], sy_a[keep])
        entry: LeaveOneOutEntry = {"snp": ids[index]}
        estimate_b = estimate.get("b")
        if estimate_b is not None:
            entry["b"] = estimate_b
            if "se" in estimate:
                entry["se"] = estimate["se"]
            if "pval" in estimate:
                entry["pval"] = estimate["pval"]
            if full_b is not None:
                delta = estimate_b - full_b
                entry["delta"] = delta
                entry["influential"] = bool(
                    np.sign(estimate_b) != np.sign(full_b) or abs(delta) > 0.2 * abs(full_b)
                )
        entries.append(entry)
    return entries


def run_mendelian_randomization(
    records: Sequence[Mapping[str, Any]],
    *,
    palindromic: PalindromicPolicy = "drop_ambiguous",
    orient_exposure: bool = True,
    methods: Sequence[str] = ("ivw", "mr_egger", "weighted_median"),
    nboot: int = 1000,
    seed: int = 0,
) -> MRResult:
    """Harmonize records and run every requested MR estimator.

    Args:
        records: Summary-statistics mappings accepted by
            :func:`harmonize_snps`.
        palindromic: Palindromic-SNP policy.
        orient_exposure: Orient instruments to a positive exposure effect.
        methods: Subset of ``ivw``, ``mr_egger`` and ``weighted_median``.
        nboot: Bootstrap replicates for the weighted median.
        seed: Bootstrap seed for reproducible output.

    Returns:
        A deterministic, JSON-serializable report with the harmonization
        accounting, instrument strength, per-method estimates, heterogeneity,
        leave-one-out sensitivity and a plain-language summary.
    """
    harmonization = harmonize_snps(
        records,
        palindromic=palindromic,
        orient_exposure=orient_exposure,
    )
    snps = harmonization["snps"]
    n = len(snps)
    result: MRResult = {
        "status": "ready",
        "n_instruments": n,
        "harmonization": harmonization,
    }
    if n < 2:
        result["status"] = "insufficient_instruments"
        result["methods"] = {}
        result["heterogeneity"] = {}
        result["leave_one_out"] = []
        result["summary"] = {
            "n_instruments": n,
            "notes": ["At least two harmonized instruments are required for MR estimation."],
        }
        return result

    bx = np.array([snp["beta_exposure"] for snp in snps])
    by = np.array([snp["beta_outcome"] for snp in snps])
    sx = np.array([snp["se_exposure"] for snp in snps])
    sy = np.array([snp["se_outcome"] for snp in snps])
    ids = [snp["snp"] for snp in snps]

    strength = instrument_strength(bx, sx)
    estimates: dict[str, MREstimate] = {}
    for method in methods:
        if method == "ivw":
            estimates["ivw"] = ivw(bx, by, sx, sy)
        elif method == "mr_egger":
            estimates["mr_egger"] = mr_egger(bx, by, sx, sy)
        elif method == "weighted_median":
            estimates["weighted_median"] = weighted_median(bx, by, sx, sy, nboot=nboot, seed=seed)
        else:
            raise ValueError(f"Unknown MR method: {method!r}")

    heterogeneity_source = estimates.get("ivw") or ivw(bx, by, sx, sy)
    heterogeneity = {
        "method": "cochran_q",
        "q": heterogeneity_source.get("q"),
        "q_df": heterogeneity_source.get("q_df"),
        "q_pval": heterogeneity_source.get("q_pval"),
        "i_squared": heterogeneity_source.get("i_squared"),
    }

    primary = estimates.get("ivw", {})
    egger = estimates.get("mr_egger", {})
    pval = primary.get("pval")
    intercept_pval = egger.get("intercept_pval")
    q_pval = heterogeneity.get("q_pval")

    notes: list[str] = []
    if strength["weak_instrument_warning"]:
        notes.append("Mean first-stage F is below 10; weak-instrument bias is possible.")
    if intercept_pval is not None and intercept_pval < 0.05:
        notes.append(
            "MR-Egger intercept test suggests directional pleiotropy; the IVW "
            "estimate may be biased."
        )
    if q_pval is not None and q_pval < 0.05:
        notes.append(
            "Cochran's Q indicates heterogeneity across instruments; the "
            "multiplicative random-effects IVW standard error is reported."
        )
    if pval is not None and pval < 0.05:
        notes.append("The IVW estimate is statistically significant at alpha = 0.05.")
    notes.append(
        "MR estimates are causal hypotheses that rely on the instrumental-variable "
        "assumptions; they are not clinical conclusions."
    )

    result.update(
        {
            "instruments": strength,
            "methods": estimates,
            "heterogeneity": heterogeneity,
            "leave_one_out": leave_one_out(bx, by, sx, sy, snp_ids=ids),
            "summary": {
                "n_instruments": n,
                "primary_method": "ivw",
                "estimate": primary.get("b"),
                "se": primary.get("se"),
                "pval": pval,
                "ci_lower": primary.get("ci_lower"),
                "ci_upper": primary.get("ci_upper"),
                "causal_evidence": bool(pval is not None and pval < 0.05),
                "directional_pleiotropy": bool(
                    intercept_pval is not None and intercept_pval < 0.05
                ),
                "heterogeneous": bool(q_pval is not None and q_pval < 0.05),
                "notes": notes,
            },
        }
    )
    return result
