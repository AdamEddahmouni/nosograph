"""Subgroup analysis and meta-regression for meta-analysis.

Subgroup analysis compares pooled effects across categorical groups and tests
whether they differ (Q-between). Meta-regression extends the random-effects
model with study-level moderators, estimating one coefficient per moderator
with Knapp-Hartung inference and a Wald omnibus test.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict

import numpy as np
from scipy import optimize, stats

from med_research.pipeline.meta_analysis.estimators import (
    Tau2Method,
    _prepare,
)


class RegressionCoefficient(TypedDict):
    """One meta-regression coefficient."""

    name: str
    estimate: float
    se: float
    statistic: float
    pval: float
    ci_lower: float
    ci_upper: float


class MetaRegressionResult(TypedDict, total=False):
    """Meta-regression fit summary."""

    k: int
    moderators: list[str]
    tau2: float
    tau2_method: str
    qe: float
    qe_df: int
    qe_pval: float
    qm: float
    qm_df: int
    qm_pval: float
    qm_f: float
    qm_f_pval: float
    r_squared: float
    knapp_hartung: bool
    coefficients: list[RegressionCoefficient]


def _design_matrix(
    moderators: Mapping[str, Sequence[float]], k: int
) -> tuple[list[str], np.ndarray]:
    names = list(moderators)
    if not names:
        raise ValueError("at least one moderator is required")
    columns = [np.ones(k)]
    for name in names:
        values = np.asarray(moderators[name], dtype=float)
        if values.ndim != 1 or values.size != k:
            raise ValueError(f"moderator {name!r} must have one value per study")
        if not np.all(np.isfinite(values)):
            raise ValueError(f"moderator {name!r} must be finite")
        if float(np.ptp(values)) == 0:
            raise ValueError(f"moderator {name!r} is constant")
        columns.append(values)
    return names, np.column_stack(columns)


def _wls(y: np.ndarray, v: np.ndarray, design: np.ndarray, tau2: float) -> dict[str, Any]:
    weights = 1.0 / (v + tau2)
    xtwx = design.T @ (design * weights[:, None])
    beta = np.linalg.solve(xtwx, design.T @ (weights * y))
    residuals = y - design @ beta
    qe = float(np.sum(weights * residuals**2))
    return {
        "weights": weights,
        "xtwx": xtwx,
        "beta": beta,
        "residuals": residuals,
        "qe": qe,
    }


def _tau2_upper_bound(y: np.ndarray, v: np.ndarray, design: np.ndarray) -> float:
    target = max(1.0, float(y.size - design.shape[1]))
    upper = max(float(np.max(v)), 1.0)
    for _ in range(60):
        fit = _wls(y, v, design, upper)
        if fit["qe"] <= target:
            return upper
        upper *= 2.0
    return upper


def _tau2_regression(y: np.ndarray, v: np.ndarray, design: np.ndarray, method: Tau2Method) -> float:
    key = str(method).strip().lower()
    k, q = y.size, design.shape[1]
    if k <= q:
        return 0.0

    if key == "dl":
        weights = 1.0 / v
        xtwx = design.T @ (design * weights[:, None])
        beta = np.linalg.solve(xtwx, design.T @ (weights * y))
        residuals = y - design @ beta
        qe = float(np.sum(weights * residuals**2))
        trace = float(np.trace(np.linalg.solve(xtwx, design.T @ (design * weights[:, None] ** 2))))
        denominator = float(np.sum(weights)) - trace
        if denominator <= 0:
            return 0.0
        return max(0.0, (qe - (k - q)) / denominator)

    def objective(tau2: float) -> float:
        fit = _wls(y, v, design, tau2)
        log_det = float(np.linalg.slogdet(fit["xtwx"])[1])
        base = float(np.sum(np.log(v + tau2))) + log_det + fit["qe"]
        if key == "ml":
            # Profile likelihood: drop the log|X'WX| term.
            return 0.5 * (float(np.sum(np.log(v + tau2))) + fit["qe"])
        return 0.5 * base

    if key == "pm":
        if _wls(y, v, design, 0.0)["qe"] <= k - q:
            return 0.0
        upper = _tau2_upper_bound(y, v, design)
        root = optimize.brentq(
            lambda tau2: _wls(y, v, design, tau2)["qe"] - (k - q),
            0.0,
            upper,
            xtol=1e-12,
            maxiter=200,
        )
        return max(0.0, float(root))

    if key not in {"ml", "reml"}:
        raise ValueError(f"Unknown tau-squared estimator: {method!r}")
    upper = _tau2_upper_bound(y, v, design)
    result = optimize.minimize_scalar(
        objective, bounds=(0.0, upper), method="bounded", options={"xatol": 1e-10}
    )
    return max(0.0, float(result.x)) if result.success else 0.0


def subgroup_analysis(
    yi: Sequence[float],
    vi: Sequence[float],
    groups: Sequence[str],
    *,
    tau2_method: Tau2Method = "reml",
    level: float = 0.95,
) -> dict[str, Any]:
    """Mixed-effects subgroup analysis with a Q-between test.

    A common between-study variance is estimated from the moderator model
    and used for each group's pooled estimate. The Q-between statistic is
    the fixed-effect decomposition ``Q_total - sum(Q_within)`` on ``G - 1``
    degrees of freedom.
    """

    y, v = _prepare(yi, vi)
    labels = [str(group) for group in groups]
    if len(labels) != y.size:
        raise ValueError("groups must have one label per study")
    if not 0 < level < 1:
        raise ValueError("level must lie strictly between 0 and 1")

    unique = sorted(set(labels))
    if len(unique) < 2:
        raise ValueError("subgroup analysis needs at least two groups")
    design = np.column_stack(
        [[1.0 if label == name else 0.0 for label in labels] for name in unique]
    )
    tau2 = _tau2_regression(y, v, design, tau2_method)
    z_critical = float(stats.norm.ppf(0.5 + level / 2))

    weights = 1.0 / (v + tau2)
    group_rows: dict[str, dict[str, Any]] = {}
    for name in unique:
        mask = np.array([label == name for label in labels])
        group_weights = weights[mask]
        total = float(np.sum(group_weights))
        estimate = float(np.sum(group_weights * y[mask]) / total)
        se = float(np.sqrt(1.0 / total))
        group_rows[name] = {
            "k": int(mask.sum()),
            "estimate": estimate,
            "se": se,
            "ci_lower": estimate - z_critical * se,
            "ci_upper": estimate + z_critical * se,
            "pval": float(2 * stats.norm.sf(abs(estimate / se))),
        }

    fixed_weights = 1.0 / v
    grand = float(np.sum(fixed_weights * y) / np.sum(fixed_weights))
    q_total = float(np.sum(fixed_weights * (y - grand) ** 2))
    q_within = 0.0
    for name in unique:
        mask = np.array([label == name for label in labels])
        group_total = float(np.sum(fixed_weights[mask]))
        group_mean = float(np.sum(fixed_weights[mask] * y[mask]) / group_total)
        q_within += float(np.sum(fixed_weights[mask] * (y[mask] - group_mean) ** 2))
    q_between = max(0.0, q_total - q_within)
    df_between = len(unique) - 1

    return {
        "k": int(y.size),
        "groups": group_rows,
        "tau2": tau2,
        "tau2_method": str(tau2_method).strip().lower(),
        "q_total": q_total,
        "q_within": q_within,
        "q_between": q_between,
        "df_between": df_between,
        "pval": float(stats.chi2.sf(q_between, df_between)),
    }


def meta_regression(
    yi: Sequence[float],
    vi: Sequence[float],
    moderators: Mapping[str, Sequence[float]],
    *,
    tau2_method: Tau2Method = "reml",
    knapp_hartung: bool = True,
    level: float = 0.95,
) -> MetaRegressionResult:
    """Mixed-effects meta-regression on study-level moderators.

    The residual between-study variance is re-estimated by ``tau2_method``
    for each candidate model. Coefficient tests use a t distribution with
    ``k - q`` degrees of freedom under Knapp-Hartung (a z distribution
    otherwise), and the omnibus test on all slopes is reported as a Wald
    statistic (and as an F statistic under Knapp-Hartung).
    """

    y, v = _prepare(yi, vi)
    names, design = _design_matrix(moderators, int(y.size))
    k, q = design.shape
    if k <= q:
        raise ValueError(f"{k} studies are not enough for {q} regression parameters")
    if not 0 < level < 1:
        raise ValueError("level must lie strictly between 0 and 1")

    tau2 = _tau2_regression(y, v, design, tau2_method)
    fit = _wls(y, v, design, tau2)
    xtwx_inv = np.linalg.inv(fit["xtwx"])
    df_residual = k - q
    scale = fit["qe"] / df_residual if knapp_hartung else 1.0
    if scale <= 0:
        scale = 1.0
    covariance = scale * xtwx_inv
    beta = fit["beta"]

    critical = float(
        stats.t.ppf(0.5 + level / 2, df_residual)
        if knapp_hartung
        else stats.norm.ppf(0.5 + level / 2)
    )
    coefficients: list[RegressionCoefficient] = []
    for index, name in enumerate(["intercept", *names]):
        se = float(np.sqrt(max(covariance[index, index], 0.0)))
        statistic = float(beta[index] / se) if se > 0 else float("nan")
        pval = (
            float(2 * stats.t.sf(abs(statistic), df_residual))
            if knapp_hartung
            else float(2 * stats.norm.sf(abs(statistic)))
        )
        coefficients.append(
            {
                "name": name,
                "estimate": float(beta[index]),
                "se": se,
                "statistic": statistic,
                "pval": pval,
                "ci_lower": float(beta[index] - critical * se),
                "ci_upper": float(beta[index] + critical * se),
            }
        )

    slope_cov = xtwx_inv[1:, 1:]
    slopes = beta[1:]
    qm = float(slopes @ np.linalg.solve(slope_cov, slopes))
    qm_df = q - 1
    result: MetaRegressionResult = {
        "k": k,
        "moderators": names,
        "tau2": tau2,
        "tau2_method": str(tau2_method).strip().lower(),
        "qe": fit["qe"],
        "qe_df": df_residual,
        "qe_pval": float(stats.chi2.sf(fit["qe"], df_residual)),
        "qm": qm,
        "qm_df": qm_df,
        "qm_pval": float(stats.chi2.sf(qm, qm_df)),
        "knapp_hartung": knapp_hartung,
        "coefficients": coefficients,
    }
    if knapp_hartung:
        f_statistic = qm / qm_df / scale
        result["qm_f"] = float(f_statistic)
        result["qm_f_pval"] = float(stats.f.sf(f_statistic, qm_df, df_residual))

    tau2_total = _tau2_regression(y, v, np.ones((k, 1)), tau2_method)
    result["r_squared"] = float(1 - tau2 / tau2_total) if tau2_total > 0 else 0.0
    return result
