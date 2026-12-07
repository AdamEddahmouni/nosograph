"""Effect-size construction for meta-analysis.

Meta-analysis pools effects that are comparable across studies, so raw
outcome data first has to be turned into an effect estimate and a standard
error on a common scale:

* 2x2 event tables -> odds ratio, risk ratio or risk difference.
* Group means -> mean difference or standardized mean difference (Hedges g).
* Correlations -> Fisher z.
* Proportions -> logit or Freeman-Tukey double arcsine.

Ratios (``or``/``rr``) and proportions (``logit``) are returned on their
transformed scale, which is where they are approximately normal and where
the pooling engine operates. Use :func:`back_transform` to interpret a
pooled estimate on the original scale.
"""

from __future__ import annotations

import math
from typing import TypedDict

Measure = str


class EffectEstimate(TypedDict):
    """One computed effect estimate on its analysis scale."""

    measure: str
    scale: str
    effect: float
    se: float
    variance: float
    corrected: bool


def _estimate(
    measure: str, effect: float, se: float, scale: str, corrected: bool
) -> EffectEstimate:
    if not math.isfinite(effect) or not math.isfinite(se) or se <= 0:
        raise ValueError(
            "the computed effect is degenerate (non-finite or zero standard error); "
            "check the input counts or supply a continuity correction"
        )
    return {
        "measure": measure,
        "scale": scale,
        "effect": effect,
        "se": se,
        "variance": se**2,
        "corrected": corrected,
    }


def effect_from_2x2(
    events_treatment: float,
    n_treatment: float,
    events_control: float,
    n_control: float,
    *,
    measure: Measure = "or",
    correction: float = 0.5,
) -> EffectEstimate:
    """Compute an effect from a 2x2 event table.

    Args:
        events_treatment: Events in the treatment arm.
        n_treatment: Subjects in the treatment arm.
        events_control: Events in the control arm.
        n_control: Subjects in the control arm.
        measure: ``"or"`` (log odds ratio), ``"rr"`` (log risk ratio) or
            ``"rd"`` (risk difference).
        correction: Continuity correction added to all four cells when a
            zero cell makes the requested measure undefined.

    Raises:
        ValueError: Counts are out of range, or the requested measure is not
            supported.
    """

    measure = measure.strip().lower()
    if measure not in {"or", "rr", "rd"}:
        raise ValueError(f"Unsupported 2x2 measure: {measure!r} (use 'or', 'rr' or 'rd')")
    for value, label in (
        (events_treatment, "events_treatment"),
        (n_treatment, "n_treatment"),
        (events_control, "events_control"),
        (n_control, "n_control"),
    ):
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{label} must be a finite non-negative count")
    if n_treatment <= 0 or n_control <= 0:
        raise ValueError("arm sizes must be positive")
    if events_treatment > n_treatment or events_control > n_control:
        raise ValueError("events cannot exceed the arm size")
    if correction < 0:
        raise ValueError("correction must be non-negative")

    a = float(events_treatment)
    c = float(events_control)
    b = float(n_treatment) - a
    d = float(n_control) - c
    corrected = False

    needs_correction = (
        (measure == "or" and min(a, b, c, d) == 0)
        or (measure == "rr" and (a == 0 or c == 0))
        or (measure == "rd" and (a in (0, n_treatment) and c in (0, n_control)))
    )
    if needs_correction and correction > 0:
        a += correction
        b += correction
        c += correction
        d += correction
        corrected = True
    n1 = a + b
    n0 = c + d

    if measure == "or":
        if min(a, b, c, d) <= 0:
            raise ValueError("odds ratios need non-zero cells; supply a positive correction")
        return _estimate(
            "or",
            math.log(a * d / (b * c)),
            math.sqrt(1 / a + 1 / b + 1 / c + 1 / d),
            "log",
            corrected,
        )
    if measure == "rr":
        if a <= 0 or c <= 0:
            raise ValueError("risk ratios need non-zero events; supply a positive correction")
        variance = 1 / a - 1 / n1 + 1 / c - 1 / n0
        return _estimate(
            "rr", math.log((a / n1) / (c / n0)), math.sqrt(max(variance, 0.0)), "log", corrected
        )
    p1 = a / n1
    p0 = c / n0
    variance = p1 * (1 - p1) / n1 + p0 * (1 - p0) / n0
    return _estimate("rd", p1 - p0, math.sqrt(variance), "identity", corrected)


def effect_from_continuous(
    mean_treatment: float,
    sd_treatment: float,
    n_treatment: float,
    mean_control: float,
    sd_control: float,
    n_control: float,
    *,
    measure: Measure = "md",
) -> EffectEstimate:
    """Compute a mean difference or Hedges g from group summaries.

    ``"md"`` is ``mean_treatment - mean_control`` with variance
    ``sd1^2/n1 + sd0^2/n0``. ``"smd"`` is Hedges' small-sample corrected g
    (``J = 1 - 3 / (4 (n1 + n0) - 9)``) with the standard large-sample
    variance ``(n1 + n0) / (n1 n0) + g^2 / (2 (n1 + n0))``.
    """

    measure = measure.strip().lower()
    if measure not in {"md", "smd"}:
        raise ValueError(f"Unsupported continuous measure: {measure!r} (use 'md' or 'smd')")
    values = {
        "mean_treatment": mean_treatment,
        "mean_control": mean_control,
        "sd_treatment": sd_treatment,
        "sd_control": sd_control,
    }
    for label, value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{label} must be finite")
    if sd_treatment <= 0 or sd_control <= 0:
        raise ValueError("standard deviations must be positive")
    if n_treatment < 2 or n_control < 2:
        raise ValueError("each arm needs at least two subjects")
    n1 = float(n_treatment)
    n0 = float(n_control)
    difference = mean_treatment - mean_control

    if measure == "md":
        variance = sd_treatment**2 / n1 + sd_control**2 / n0
        return _estimate("md", difference, math.sqrt(variance), "identity", False)

    df = n1 + n0 - 2
    pooled_sd = math.sqrt(((n1 - 1) * sd_treatment**2 + (n0 - 1) * sd_control**2) / df)
    if pooled_sd <= 0:
        raise ValueError("the pooled standard deviation is zero")
    d = difference / pooled_sd
    j = 1 - 3 / (4 * (n1 + n0) - 9)
    g = j * d
    variance = (n1 + n0) / (n1 * n0) + g**2 / (2 * (n1 + n0))
    return _estimate("smd", g, math.sqrt(variance), "identity", False)


def effect_from_correlation(r: float, n: float, *, measure: Measure = "z") -> EffectEstimate:
    """Compute Fisher's z for a correlation measured in ``n`` subjects."""

    measure = measure.strip().lower()
    if measure not in {"z", "fisher_z"}:
        raise ValueError(f"Unsupported correlation measure: {measure!r} (use 'z')")
    if not math.isfinite(r) or not math.isfinite(n):
        raise ValueError("r and n must be finite")
    if not -1 < r < 1:
        raise ValueError("r must be strictly between -1 and 1")
    if n <= 3:
        raise ValueError("n must exceed 3 to estimate the variance of Fisher's z")
    return _estimate("z", math.atanh(r), math.sqrt(1 / (n - 3)), "fisher_z", False)


def effect_from_proportion(
    events: float,
    total: float,
    *,
    measure: Measure = "logit",
    correction: float = 0.5,
) -> EffectEstimate:
    """Compute a transformed proportion from ``events`` out of ``total``.

    ``"logit"`` uses ``log(p / (1 - p))`` with variance ``1/x + 1/(n - x)``,
    applying a continuity correction of ``correction`` when every subject or
    no subject had the event. ``"ft"`` is the Freeman-Tukey double arcsine
    transform ``asin(sqrt(x / (n + 1))) + asin(sqrt((x + 1) / (n + 1)))`` with
    variance ``1 / (n + 0.5)``.
    """

    measure = measure.strip().lower()
    if measure not in {"logit", "ft"}:
        raise ValueError(f"Unsupported proportion measure: {measure!r} (use 'logit' or 'ft')")
    if not math.isfinite(events) or not math.isfinite(total):
        raise ValueError("events and total must be finite")
    if total < 1:
        raise ValueError("total must be at least one")
    if events < 0 or events > total:
        raise ValueError("events must lie between zero and total")
    if correction < 0:
        raise ValueError("correction must be non-negative")

    if measure == "ft":
        t = math.asin(math.sqrt(events / (total + 1))) + math.asin(
            math.sqrt((events + 1) / (total + 1))
        )
        return _estimate("ft", t, math.sqrt(1 / (total + 0.5)), "double_arcsine", False)

    corrected = events in (0, total)
    x = events
    n = total
    if corrected:
        if correction == 0:
            raise ValueError("logit proportions with zero cells need a positive correction")
        x += correction
        n += 2 * correction
    p = x / n
    return _estimate(
        "logit", math.log(p / (1 - p)), math.sqrt(1 / x + 1 / (n - x)), "logit", corrected
    )


def back_transform(value: float, measure: Measure) -> float:
    """Map a pooled estimate back to the original scale where one exists.

    ``or``/``rr``/``logit`` are exponentiated, Fisher's ``z`` becomes a
    correlation via ``tanh``, and identity-scale measures are returned
    unchanged. The Freeman-Tukey double arcsine has no exact inverse here, so
    its pooled value is returned as-is.
    """

    measure = measure.strip().lower()
    if measure in {"or", "rr", "logit"}:
        return math.exp(value)
    if measure in {"z", "fisher_z"}:
        return math.tanh(value)
    return value
