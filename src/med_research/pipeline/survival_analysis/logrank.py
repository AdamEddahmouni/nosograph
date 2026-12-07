"""Log-rank family of survival tests, plus log-rank study design.

The k-sample log-rank test compares observed and expected event counts across
groups at every distinct event time. At event time ``u`` with ``n`` subjects at
risk, ``d`` events and ``n_g``/``d_g`` in group ``g``:

    O_g = sum d_g          E_g = sum d * n_g / n
    V_gh = sum w(u)^2 * [d * p_g * p_h * (n - d) / (n - 1)]

with ``p_g = n_g / n`` and a weight ``w(u)`` that selects the test variant:

* ``logrank`` (Mantel-Haenszel): ``w = 1`` (Peto-Mantel-Haenszel).
* ``gehan`` (Wilcoxon): ``w = n`` - emphasises early differences.
* ``tarone_ware``: ``w = sqrt(n)``.
* ``peto``: ``w`` = the Peto-Peto modified survival estimate.
* ``fleming_harrington``: ``w = S(u-)^q * (1 - S(u-))^p`` where ``S`` is the
  pooled Kaplan-Meier curve; ``q = p = 0`` recovers the standard log-rank.

The statistic is ``(O - E)' V^+ (O - E)`` over ``k - 1`` independent groups,
chi-square with ``k - 1`` degrees of freedom. Strata (e.g. study centre, sex)
are handled by summing ``O - E`` and ``V`` across strata before the quadratic
form. Pairwise tests with Benjamini-Hochberg adjusted p-values are provided
for post-hoc comparisons.

The module also implements Schoenfeld's event-driven sample-size formulas for
planning a log-rank test.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal, TypedDict

import numpy as np
from scipy import stats

from med_research.pipeline.survival_analysis.data import validate_survival_arrays

WeightKind = Literal["logrank", "gehan", "tarone_ware", "peto", "fleming_harrington"]
WEIGHT_KINDS: tuple[str, ...] = (
    "logrank",
    "gehan",
    "tarone_ware",
    "peto",
    "fleming_harrington",
)


class LogRankResult(TypedDict, total=False):
    """Outcome of one k-sample log-rank test."""

    test: str
    weight: str
    weight_parameters: dict[str, float]
    stratified: bool
    n_strata: int
    n: int
    n_events: int
    groups: list[str]
    n_by_group: dict[str, int]
    events_by_group: dict[str, int]
    observed: dict[str, float]
    expected: dict[str, float]
    statistic: float
    df: int
    pval: float
    notes: list[str]


class PairwiseLogRank(TypedDict, total=False):
    """One two-sample post-hoc comparison."""

    group_a: str
    group_b: str
    statistic: float
    df: int
    pval: float
    p_adjusted: float
    n_a: int
    n_b: int
    events_a: int
    events_b: int


def _validate_weight(weight: str, fh_q: float, fh_p: float) -> None:
    if weight not in WEIGHT_KINDS:
        raise ValueError(f"Unknown log-rank weight: {weight!r}")
    if weight == "fleming_harrington" and (fh_q < 0 or fh_p < 0):
        raise ValueError("Fleming-Harrington exponents must be non-negative")


def _safe_power(base: float, exponent: float) -> float:
    """``base ** exponent`` with the convention ``0 ** 0 == 1``."""

    if exponent == 0:
        return 1.0
    if base <= 0:
        return 0.0
    return base**exponent


def _weight(
    kind: str,
    at_risk: int,
    pooled_survival: float,
    peto_survival: float,
    fh_q: float,
    fh_p: float,
) -> float:
    if kind == "logrank":
        return 1.0
    if kind == "gehan":
        return float(at_risk)
    if kind == "tarone_ware":
        return math.sqrt(at_risk)
    if kind == "peto":
        return peto_survival
    return _safe_power(pooled_survival, fh_q) * _safe_power(1.0 - pooled_survival, fh_p)


def _chi_square(statistic: float, df: int) -> float:
    if df <= 0:
        return 1.0
    return float(stats.chi2.sf(max(0.0, statistic), df))


def logrank_test(
    times: Sequence[float],
    events: Sequence[bool | int],
    groups: Sequence[Any],
    *,
    strata: Sequence[Any] | None = None,
    weight: WeightKind = "logrank",
    fh_q: float = 0.0,
    fh_p: float = 0.0,
) -> LogRankResult:
    """Run a (optionally stratified and weighted) k-sample log-rank test.

    Args:
        times: Follow-up durations.
        events: Event indicators.
        groups: Group label per subject (at least two distinct labels).
        strata: Optional stratum label per subject; the statistic is
            aggregated over strata.
        weight: One of :data:`WEIGHT_KINDS`.
        fh_q: Fleming-Harrington ``q`` (emphasises early differences).
        fh_p: Fleming-Harrington ``p`` (emphasises late differences).

    Returns:
        Observed/expected counts per group, the chi-square statistic and a
        plain-language note list.
    """

    _validate_weight(weight, fh_q, fh_p)
    time_array, event_array = validate_survival_arrays(times, events)

    group_array = np.asarray([str(group) for group in groups], dtype=object)
    if group_array.ndim != 1 or group_array.size != time_array.size:
        raise ValueError("groups must be one-dimensional and match the times length")
    labels = list(dict.fromkeys(group_array.tolist()))
    if len(labels) < 2:
        raise ValueError("at least two groups are required")

    if strata is None:
        stratum_array = np.full(time_array.size, "all", dtype=object)
        stratified = False
    else:
        stratum_array = np.asarray([str(stratum) for stratum in strata], dtype=object)
        if stratum_array.ndim != 1 or stratum_array.size != time_array.size:
            raise ValueError("strata must be one-dimensional and match the times length")
        stratified = True
    stratum_labels = list(dict.fromkeys(stratum_array.tolist()))

    k = len(labels)
    observed = np.zeros(k)
    expected = np.zeros(k)
    delta = np.zeros(k)
    variance = np.zeros((k, k))

    for stratum in stratum_labels:
        mask = stratum_array == stratum
        stratum_times = time_array[mask]
        stratum_events = event_array[mask]
        stratum_groups = group_array[mask]
        pooled_survival = 1.0
        peto_survival = 1.0
        for event_time in np.unique(stratum_times[stratum_events]):
            at_risk_mask = stratum_times >= event_time
            at_risk = int(at_risk_mask.sum())
            tied_events = (stratum_times == event_time) & stratum_events
            total_events = int(tied_events.sum())
            counts = np.array(
                [np.sum(tied_events & (stratum_groups == label)) for label in labels],
                dtype=float,
            )
            risk = np.array(
                [np.sum(at_risk_mask & (stratum_groups == label)) for label in labels],
                dtype=float,
            )
            w = _weight(weight, at_risk, pooled_survival, peto_survival, fh_q, fh_p)
            proportions = risk / at_risk
            observed += counts
            expected += total_events * proportions
            delta += w * (counts - total_events * proportions)
            factor = (at_risk - total_events) / (at_risk - 1) if at_risk > 1 else 0.0
            for a in range(k):
                variance[a, a] += (
                    w * w * total_events * proportions[a] * (1.0 - proportions[a]) * factor
                )
                for b in range(a + 1, k):
                    term = w * w * total_events * proportions[a] * proportions[b] * factor
                    variance[a, b] -= term
                    variance[b, a] -= term
            pooled_survival *= 1.0 - total_events / at_risk
            peto_survival *= 1.0 - total_events / (at_risk + 1)

    reduced_delta = delta[:-1]
    reduced_variance = variance[:-1, :-1]
    notes: list[str] = []
    if np.allclose(reduced_variance, 0.0):
        statistic = 0.0
        notes.append("The weighted variance is zero; the test has no information.")
    else:
        try:
            statistic = float(reduced_delta @ np.linalg.solve(reduced_variance, reduced_delta))
        except np.linalg.LinAlgError:
            statistic = float(reduced_delta @ np.linalg.pinv(reduced_variance) @ reduced_delta)
            notes.append("The variance matrix is singular; a pseudo-inverse was used.")
    statistic = max(0.0, statistic)
    df = k - 1
    pval = _chi_square(statistic, df)
    if not np.any(event_array):
        notes.append("No events were observed; the test has no power.")

    return {
        "test": "logrank",
        "weight": weight,
        "weight_parameters": ({"q": fh_q, "p": fh_p} if weight == "fleming_harrington" else {}),
        "stratified": stratified,
        "n_strata": len(stratum_labels),
        "n": int(time_array.size),
        "n_events": int(event_array.sum()),
        "groups": labels,
        "n_by_group": {label: int(np.sum(group_array == label)) for label in labels},
        "events_by_group": {
            label: int(np.sum(event_array & (group_array == label))) for label in labels
        },
        "observed": {label: float(observed[index]) for index, label in enumerate(labels)},
        "expected": {label: float(expected[index]) for index, label in enumerate(labels)},
        "statistic": statistic,
        "df": df,
        "pval": pval,
        "notes": notes,
    }


def benjamini_hochberg(pvalues: Sequence[float]) -> list[float]:
    """Return Benjamini-Hochberg adjusted p-values in the input order."""

    values = np.asarray(pvalues, dtype=float)
    if values.ndim != 1:
        raise ValueError("pvalues must be one-dimensional")
    if values.size == 0:
        return []
    if np.any((values < 0.0) | (values > 1.0) | ~np.isfinite(values)):
        raise ValueError("pvalues must be finite and between 0 and 1")
    order = np.argsort(values, kind="stable")
    m = values.size
    adjusted = np.empty(m)
    running = 1.0
    for rank in range(m, 0, -1):
        index = order[rank - 1]
        running = min(running, values[index] * m / rank)
        adjusted[index] = min(1.0, running)
    # BH adjusted p-values are never below the raw ones; enforce it exactly
    # so floating-point rounding cannot invert the order.
    adjusted = np.minimum(1.0, np.maximum(adjusted, values))
    return [float(value) for value in adjusted]


def pairwise_logrank(
    times: Sequence[float],
    events: Sequence[bool | int],
    groups: Sequence[Any],
    *,
    strata: Sequence[Any] | None = None,
    weight: WeightKind = "logrank",
    fh_q: float = 0.0,
    fh_p: float = 0.0,
) -> list[PairwiseLogRank]:
    """Run every two-group comparison and adjust p-values with BH."""

    time_array, event_array = validate_survival_arrays(times, events)
    group_array = np.asarray([str(group) for group in groups], dtype=object)
    if group_array.ndim != 1 or group_array.size != time_array.size:
        raise ValueError("groups must be one-dimensional and match the times length")
    labels = list(dict.fromkeys(group_array.tolist()))
    if len(labels) < 2:
        raise ValueError("at least two groups are required")
    stratum_array = (
        None if strata is None else np.asarray([str(stratum) for stratum in strata], dtype=object)
    )

    entries: list[PairwiseLogRank] = []
    for first in range(len(labels)):
        for second in range(first + 1, len(labels)):
            mask = np.isin(group_array, [labels[first], labels[second]])
            result = logrank_test(
                time_array[mask],
                event_array[mask],
                group_array[mask],
                strata=None if stratum_array is None else stratum_array[mask],
                weight=weight,
                fh_q=fh_q,
                fh_p=fh_p,
            )
            entries.append(
                {
                    "group_a": labels[first],
                    "group_b": labels[second],
                    "statistic": result["statistic"],
                    "df": result["df"],
                    "pval": result["pval"],
                    "n_a": result["n_by_group"].get(labels[first], 0),
                    "n_b": result["n_by_group"].get(labels[second], 0),
                    "events_a": result["events_by_group"].get(labels[first], 0),
                    "events_b": result["events_by_group"].get(labels[second], 0),
                }
            )

    adjusted = benjamini_hochberg([entry["pval"] for entry in entries])
    for entry, value in zip(entries, adjusted, strict=True):
        entry["p_adjusted"] = value
    return entries


def _validate_design_inputs(hazard_ratio: float, alpha: float, allocation: float) -> None:
    if not math.isfinite(hazard_ratio) or hazard_ratio <= 0:
        raise ValueError("hazard_ratio must be positive")
    if hazard_ratio == 1:
        raise ValueError("hazard_ratio must differ from 1 to compute power")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be between 0 and 1")
    if not 0.0 < allocation < 1.0:
        raise ValueError("allocation must be between 0 and 1")


def required_events(
    hazard_ratio: float,
    *,
    alpha: float = 0.05,
    power: float = 0.8,
    allocation: float = 0.5,
) -> int:
    """Events needed for a log-rank test (Schoenfeld's formula).

    ``d = (z_{1-alpha/2} + z_power)^2 / (log(HR)^2 * pi * (1 - pi))`` where
    ``pi`` is the fraction allocated to the first group.
    """

    _validate_design_inputs(hazard_ratio, alpha, allocation)
    if not 0.0 < power < 1.0:
        raise ValueError("power must be between 0 and 1")
    z_alpha = float(stats.norm.ppf(1.0 - alpha / 2.0))
    z_power = float(stats.norm.ppf(power))
    events = (z_alpha + z_power) ** 2 / (
        math.log(hazard_ratio) ** 2 * allocation * (1.0 - allocation)
    )
    return math.ceil(events)


def logrank_power(
    n_events: int,
    hazard_ratio: float,
    *,
    alpha: float = 0.05,
    allocation: float = 0.5,
) -> float:
    """Power of a log-rank test with ``n_events`` observed events."""

    if n_events < 1:
        raise ValueError("n_events must be at least 1")
    _validate_design_inputs(hazard_ratio, alpha, allocation)
    z_alpha = float(stats.norm.ppf(1.0 - alpha / 2.0))
    noncentrality = math.sqrt(n_events * allocation * (1.0 - allocation)) * abs(
        math.log(hazard_ratio)
    )
    return float(stats.norm.cdf(noncentrality - z_alpha))


def required_sample_size(events: int, *, probability_event: float) -> int:
    """Subjects needed to observe ``events`` events.

    ``probability_event`` is the probability that a subject has an observed
    event during the study (1 - censoring probability).
    """

    if events < 1:
        raise ValueError("events must be at least 1")
    if not 0.0 < probability_event <= 1.0:
        raise ValueError("probability_event must be between 0 and 1")
    return math.ceil(events / probability_event)
