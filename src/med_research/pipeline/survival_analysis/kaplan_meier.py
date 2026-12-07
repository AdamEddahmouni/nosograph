"""Kaplan-Meier product-limit estimation for right-censored survival data.

The estimator is the standard non-parametric maximum likelihood estimate of
the survival function:

    S(t) = prod_{u <= t} (1 - d_u / n_u)

where ``d_u`` is the number of events and ``n_u`` the number at risk at the
distinct event time ``u``. Uncertainty uses Greenwood's formula

    Var(S(t)) = S(t)^2 * sum_{u <= t} d_u / (n_u * (n_u - d_u))

with the usual convention that a time where everybody at risk has an event
contributes zero to the sum. Three interval transformations are provided:
plain (``S +/- z*se``), log (``exp(log S +/- z*se/S)``) and the default
complementary log-log (``S^{exp(+/- z*se(log(-log S)))}``), which keeps
intervals inside ``[0, 1]`` and behaves better near the tails.

The restricted mean survival time (RMST) is the area under the survival curve
up to a horizon ``tau`` - the average event-free time during follow-up - with
the Greenwood-type variance of Klein and Moeschberger.

All functions are pure, offline and deterministic.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TypedDict

import numpy as np
from scipy import stats

from med_research.pipeline.survival_analysis.data import validate_survival_arrays

CI_METHODS = ("log-log", "plain", "log")
DEFAULT_QUANTILE_PROBABILITIES = (0.25, 0.5, 0.75)


class KMPoint(TypedDict):
    """One step of the Kaplan-Meier curve (a distinct event time)."""

    time: float
    at_risk: int
    events: int
    censored: int
    survival: float
    se: float
    ci_lower: float
    ci_upper: float


class KMQuantile(TypedDict):
    """One survival quantile (time at which ``S`` falls to ``probability``)."""

    probability: float
    time: float | None


class RMSTEstimate(TypedDict):
    """Restricted mean survival time up to ``tau``."""

    tau: float
    rmst: float
    se: float
    ci_lower: float
    ci_upper: float


class KaplanMeierResult(TypedDict, total=False):
    """Kaplan-Meier curve with summaries."""

    label: str
    n: int
    n_events: int
    n_censored: int
    max_time: float
    confidence: float
    ci_method: str
    points: list[KMPoint]
    median_survival: float | None
    quantiles: list[KMQuantile]
    rmst: RMSTEstimate
    notes: list[str]


class RMSTDifference(TypedDict):
    """Two-sample difference in restricted mean survival time."""

    tau: float
    rmst_a: float
    rmst_b: float
    difference: float
    se: float
    z: float
    pval: float
    ci_lower: float
    ci_upper: float


def _z_value(confidence: float) -> float:
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")
    return float(stats.norm.ppf(1.0 - (1.0 - confidence) / 2.0))


def _survival_ci(survival: float, se: float, method: str, z: float) -> tuple[float, float]:
    """Transform a pointwise interval onto the survival scale."""

    if method == "plain":
        return max(0.0, survival - z * se), min(1.0, survival + z * se)
    if survival >= 1.0:
        return 1.0, 1.0
    if survival <= 0.0:
        return 0.0, 0.0
    if method == "log":
        lower = math.exp(math.log(survival) - z * se / survival)
        upper = math.exp(math.log(survival) + z * se / survival)
        return max(0.0, lower), min(1.0, upper)
    # Complementary log-log: symmetric on log(-log S).
    log_neg_log = math.log(-math.log(survival))
    delta = z * se / (survival * abs(math.log(survival)))
    return (
        math.exp(-math.exp(log_neg_log + delta)),
        math.exp(-math.exp(log_neg_log - delta)),
    )


def kaplan_meier(
    times: Sequence[float],
    events: Sequence[bool | int],
    *,
    label: str = "all",
    ci_method: str = "log-log",
    confidence: float = 0.95,
    tau: float | None = None,
    quantile_probabilities: Sequence[float] = DEFAULT_QUANTILE_PROBABILITIES,
) -> KaplanMeierResult:
    """Estimate the survival curve for one group.

    Args:
        times: Follow-up durations (finite, non-negative).
        events: Event indicators (boolean or 0/1).
        label: Group label carried into the result.
        ci_method: ``"log-log"`` (default), ``"plain"`` or ``"log"``.
        confidence: Two-sided interval level.
        tau: RMST horizon. Defaults to the largest event time.
        quantile_probabilities: Probabilities for the survival quantiles.

    Returns:
        A JSON-serializable curve with one point per distinct event time,
        median/quantile survival, RMST and notes.
    """

    if ci_method not in CI_METHODS:
        raise ValueError(f"Unknown CI method: {ci_method!r} (use one of {', '.join(CI_METHODS)})")
    z = _z_value(confidence)
    time_array, event_array = validate_survival_arrays(times, events)

    order = np.argsort(time_array, kind="stable")
    sorted_times = time_array[order]
    sorted_events = event_array[order]

    points: list[KMPoint] = []
    survival = 1.0
    greenwood = 0.0
    for event_time in np.unique(sorted_times[sorted_events]):
        at_risk = int(np.sum(sorted_times >= event_time))
        events_here = int(np.sum((sorted_times == event_time) & sorted_events))
        censored_here = int(np.sum((sorted_times == event_time) & ~sorted_events))
        survival *= 1.0 - events_here / at_risk
        if at_risk > events_here:
            greenwood += events_here / (at_risk * (at_risk - events_here))
        se = math.sqrt(survival**2 * greenwood)
        lower, upper = _survival_ci(survival, se, ci_method, z)
        points.append(
            {
                "time": float(event_time),
                "at_risk": at_risk,
                "events": events_here,
                "censored": censored_here,
                "survival": survival,
                "se": se,
                "ci_lower": lower,
                "ci_upper": upper,
            }
        )

    for probability in quantile_probabilities:
        if not 0.0 < probability < 1.0:
            raise ValueError("quantile probabilities must be between 0 and 1")

    quantiles: list[KMQuantile] = [
        {
            "probability": float(probability),
            "time": next(
                (point["time"] for point in points if point["survival"] <= 1.0 - probability),
                None,
            ),
        }
        for probability in quantile_probabilities
    ]

    effective_tau = float(tau) if tau is not None else float(sorted_times.max())
    if effective_tau < 0:
        raise ValueError("tau must be non-negative")
    notes: list[str] = []
    if tau is None and points:
        notes.append(
            "RMST defaults to tau = the largest observed follow-up time; "
            "pre-specify tau for a meaningful comparison."
        )
    elif tau is not None and points and effective_tau > float(sorted_times.max()):
        notes.append("tau exceeds the largest observed follow-up time; the curve is held constant.")

    return {
        "label": label,
        "n": int(time_array.size),
        "n_events": int(event_array.sum()),
        "n_censored": int((~event_array).sum()),
        "max_time": float(sorted_times.max()),
        "confidence": confidence,
        "ci_method": ci_method,
        "points": points,
        "median_survival": next(
            (point["time"] for point in points if point["survival"] <= 0.5),
            None,
        ),
        "quantiles": quantiles,
        "rmst": _rmst_estimate(points, effective_tau, z),
        "notes": notes,
    }


def _rmst_estimate(points: Sequence[KMPoint], tau: float, z: float) -> RMSTEstimate:
    """Area under the KM curve to ``tau`` with Klein-Moeschberger variance."""

    area = 0.0
    previous_time = 0.0
    previous_survival = 1.0
    for point in points:
        if point["time"] >= tau:
            break
        area += previous_survival * (point["time"] - previous_time)
        previous_time = point["time"]
        previous_survival = point["survival"]
    area += previous_survival * max(0.0, tau - previous_time)

    variance = 0.0
    remaining = 0.0
    next_time = tau
    for point in reversed(points):
        if point["time"] >= tau:
            remaining = 0.0
            next_time = tau
            continue
        segment = min(next_time, tau) - point["time"]
        remaining = point["survival"] * segment + remaining
        at_risk = point["at_risk"]
        events = point["events"]
        if at_risk > events:
            variance += remaining**2 * events / (at_risk * (at_risk - events))
        next_time = point["time"]

    se = math.sqrt(variance)
    return {
        "tau": tau,
        "rmst": area,
        "se": se,
        "ci_lower": max(0.0, area - z * se),
        "ci_upper": area + z * se,
    }


def survival_at(result: KaplanMeierResult, time: float) -> float:
    """Evaluate the right-continuous KM curve at ``time``."""

    survival = 1.0
    for point in result.get("points", []):
        if point["time"] > time:
            break
        survival = point["survival"]
    return survival


def number_at_risk(times: Sequence[float], time: float) -> int:
    """Number of subjects still at risk just before ``time``."""

    time_array = np.asarray(times, dtype=float)
    if time_array.ndim != 1 or time_array.size == 0:
        raise ValueError("times must be a non-empty one-dimensional sequence")
    if not np.all(np.isfinite(time_array)):
        raise ValueError("times must be finite")
    return int(np.sum(time_array >= time))


def at_risk_table(
    times: Sequence[float],
    events: Sequence[bool | int],
    time_points: Sequence[float],
) -> list[dict[str, float | int]]:
    """At-risk / cumulative-event rows at the requested time points."""

    time_array, event_array = validate_survival_arrays(times, events)
    rows: list[dict[str, float | int]] = []
    for point in time_points:
        if not math.isfinite(point):
            raise ValueError("time points must be finite")
        rows.append(
            {
                "time": float(point),
                "at_risk": int(np.sum(time_array >= point)),
                "events_before": int(np.sum(event_array & (time_array < point))),
                "censored_before": int(np.sum(~event_array & (time_array < point))),
            }
        )
    return rows


def rmst_difference(
    result_a: KaplanMeierResult,
    result_b: KaplanMeierResult,
    *,
    tau: float | None = None,
    confidence: float = 0.95,
) -> RMSTDifference:
    """Compare RMST between two groups with a normal-approximation z test.

    ``tau`` defaults to the shorter of the two largest event times so neither
    curve is extrapolated beyond its own follow-up.
    """

    z_value = _z_value(confidence)
    if tau is None:
        tau = min(
            result_a["points"][-1]["time"] if result_a.get("points") else 0.0,
            result_b["points"][-1]["time"] if result_b.get("points") else 0.0,
        )
    if tau <= 0:
        raise ValueError("tau must be positive")

    estimate_a = _rmst_estimate(result_a.get("points", []), float(tau), z_value)
    estimate_b = _rmst_estimate(result_b.get("points", []), float(tau), z_value)
    difference = estimate_a["rmst"] - estimate_b["rmst"]
    se = math.sqrt(estimate_a["se"] ** 2 + estimate_b["se"] ** 2)
    if se > 0:
        z_stat = difference / se
        pval = float(2.0 * stats.norm.sf(abs(z_stat)))
    else:
        z_stat = 0.0
        pval = 1.0 if difference == 0 else 0.0
    return {
        "tau": float(tau),
        "rmst_a": estimate_a["rmst"],
        "rmst_b": estimate_b["rmst"],
        "difference": difference,
        "se": se,
        "z": z_stat,
        "pval": pval,
        "ci_lower": difference - z_value * se,
        "ci_upper": difference + z_value * se,
    }
