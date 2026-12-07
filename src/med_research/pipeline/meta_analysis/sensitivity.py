"""Sensitivity and influence diagnostics for meta-analysis.

Leave-one-out re-estimation shows how much each study drives the pooled
effect. Influence diagnostics use the random-effects weighted least-squares
representation (weights ``1 / (vi + tau2)``) to report standardized
residuals, leverage, Cook's distance and DFBETAS for each study.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

import numpy as np

from med_research.pipeline.meta_analysis.estimators import (
    Tau2Method,
    _prepare,
    estimate_tau2,
    heterogeneity,
    random_effects,
)


class LeaveOneOutEntry(TypedDict, total=False):
    """One leave-one-out re-estimate."""

    study: str
    estimate: float
    se: float
    pval: float
    ci_lower: float
    ci_upper: float
    tau2: float
    i_squared: float
    delta: float
    influential: bool


class InfluenceEntry(TypedDict):
    """One study's influence diagnostics."""

    study: str
    residual: float
    standardized_residual: float
    hat: float
    cook_distance: float
    dfbetas: float
    influential: bool


def _study_ids(k: int, study_ids: Sequence[str] | None) -> list[str]:
    if study_ids is None:
        return [f"study_{index + 1}" for index in range(k)]
    ids = [str(study) for study in study_ids]
    if len(ids) != k:
        raise ValueError("study_ids must have one entry per study")
    return ids


def leave_one_out(
    yi: Sequence[float],
    vi: Sequence[float],
    *,
    study_ids: Sequence[str] | None = None,
    tau2_method: Tau2Method = "reml",
    hksj: bool = True,
) -> list[LeaveOneOutEntry]:
    """Re-pool after dropping each study once.

    A study is flagged ``influential`` when dropping it flips the sign of the
    pooled estimate, flips whether the confidence interval excludes zero, or
    moves the estimate by more than half of its full-sample size. Fewer than
    three studies returns an empty list.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return []
    ids = _study_ids(k, study_ids)
    full = random_effects(y, v, tau2_method=tau2_method, hksj=hksj)
    full_estimate = float(full["estimate"])
    full_significant = bool(full["ci_lower"] > 0 or full["ci_upper"] < 0)

    entries: list[LeaveOneOutEntry] = []
    for index in range(k):
        keep = np.ones(k, dtype=bool)
        keep[index] = False
        estimate = random_effects(y[keep], v[keep], tau2_method=tau2_method, hksj=hksj)
        value = float(estimate["estimate"])
        significant = bool(estimate["ci_lower"] > 0 or estimate["ci_upper"] < 0)
        delta = value - full_estimate
        entry: LeaveOneOutEntry = {
            "study": ids[index],
            "estimate": value,
            "se": float(estimate["se"]),
            "pval": float(estimate["pval"]),
            "ci_lower": float(estimate["ci_lower"]),
            "ci_upper": float(estimate["ci_upper"]),
            "tau2": float(estimate.get("tau2", 0.0)),
            "i_squared": float(heterogeneity(y[keep], v[keep])["i_squared"]),
            "delta": delta,
            "influential": bool(
                np.sign(value) != np.sign(full_estimate)
                or significant != full_significant
                or abs(delta) > 0.5 * abs(full_estimate)
            ),
        }
        entries.append(entry)
    return entries


def influence_diagnostics(
    yi: Sequence[float],
    vi: Sequence[float],
    *,
    study_ids: Sequence[str] | None = None,
    tau2_method: Tau2Method = "reml",
) -> list[InfluenceEntry]:
    """Per-study influence diagnostics for the random-effects model.

    With weights ``w_i = 1 / (vi + tau2)`` and ``mu`` the pooled estimate:

    * ``hat_i = w_i / sum(w)``
    * ``standardized_residual = (y_i - mu) / sqrt((vi + tau2) (1 - hat_i))``
    * ``cook_distance = residual^2 * hat_i / ((vi + tau2) (1 - hat_i)^2)``
    * ``dfbetas = (mu - mu_without_i) / se(mu_without_i)``

    A study is flagged ``influential`` when ``|dfbetas| > 1`` or its Cook's
    distance exceeds ``4 / k``.
    """

    y, v = _prepare(yi, vi)
    k = int(y.size)
    if k < 3:
        return []
    ids = _study_ids(k, study_ids)
    tau2 = estimate_tau2(y, v, method=tau2_method)
    weights = 1.0 / (v + tau2)
    total = float(np.sum(weights))
    estimate = float(np.sum(weights * y) / total)
    hat = weights / total
    residual = y - estimate

    entries: list[InfluenceEntry] = []
    for index in range(k):
        keep = np.ones(k, dtype=bool)
        keep[index] = False
        total_minus = float(np.sum(weights[keep]))
        estimate_minus = float(np.sum(weights[keep] * y[keep]) / total_minus)
        se_minus = float(np.sqrt(1.0 / total_minus))
        dfbetas = (estimate - estimate_minus) / se_minus
        cook = float(
            residual[index] ** 2 * hat[index] / ((v[index] + tau2) * (1 - hat[index]) ** 2)
        )
        entries.append(
            {
                "study": ids[index],
                "residual": float(residual[index]),
                "standardized_residual": float(
                    residual[index] / np.sqrt((v[index] + tau2) * (1 - hat[index]))
                ),
                "hat": float(hat[index]),
                "cook_distance": cook,
                "dfbetas": float(dfbetas),
                "influential": bool(abs(dfbetas) > 1 or cook > 4 / k),
            }
        )
    return entries
