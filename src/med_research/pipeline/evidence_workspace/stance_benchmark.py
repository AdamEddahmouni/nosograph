"""Labeled stance benchmark for the deterministic claim extractor (#201).

The contradiction scan was refuted because no contested entity was found: the
extractor produced almost no stance-bearing claims. This benchmark fixes a
small hand-labeled set of abstract sentences and measures contradiction recall
and precision, so a cue change is evaluated instead of assumed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

from .extraction import CONTRADICTION_TERMS, stance_of

__all__ = [
    "STANCE_CASES",
    "StanceCase",
    "evaluate_stance",
    "wilson_interval",
]

Stance = Literal["supports", "contradicts"]


@dataclass(frozen=True)
class StanceCase:
    """One labeled sentence and the stance an extractor should assign."""

    text: str
    expected: Stance


STANCE_CASES: tuple[StanceCase, ...] = (
    StanceCase("Belimumab failed to reduce disease activity in patients with SLE.", "contradicts"),
    StanceCase("Anifrolumab did not meet the primary endpoint.", "contradicts"),
    StanceCase(
        "There was no significant improvement in SRI-4 response with rituximab.",
        "contradicts",
    ),
    StanceCase(
        "Voclosporin was not superior to placebo for complete renal response.", "contradicts"
    ),
    StanceCase("Hydroxychloroquine did not reduce flare rates.", "contradicts"),
    StanceCase("Mycophenolate was ineffective in this cohort.", "contradicts"),
    StanceCase("Baricitinib showed no benefit over placebo.", "contradicts"),
    StanceCase("Tofacitinib treatment worsened disease activity.", "contradicts"),
    StanceCase("The rs7574865 variant was not associated with lupus nephritis.", "contradicts"),
    StanceCase("The trial was terminated for lack of efficacy.", "contradicts"),
    StanceCase("Belimumab significantly reduced disease activity.", "supports"),
    StanceCase("Anifrolumab improved SRI-4 response compared with placebo.", "supports"),
    StanceCase("Rituximab achieved the primary endpoint.", "supports"),
    StanceCase("Hydroxychloroquine reduced flare rates.", "supports"),
    StanceCase("Mycophenolate was effective in this cohort.", "supports"),
    StanceCase("Baricitinib demonstrated benefit over placebo.", "supports"),
    # Known limitation: a plain cue matcher reads the negated negative as negative.
    StanceCase("Contrary to earlier reports, belimumab was not ineffective.", "supports"),
)


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion (clamped to [0, 1])."""
    if total <= 0:
        return (0.0, 1.0)
    proportion = successes / total
    denominator = 1 + z * z / total
    centre = (proportion + z * z / (2 * total)) / denominator
    margin = (
        z
        * ((proportion * (1 - proportion) / total + z * z / (4 * total * total)) ** 0.5)
        / denominator
    )
    return (round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4))


def evaluate_stance(
    cases: Sequence[StanceCase] = STANCE_CASES,
    cues: tuple[str, ...] = CONTRADICTION_TERMS,
) -> dict[str, object]:
    """Recall/precision of contradiction detection under one cue list."""
    true_positive = sum(
        1
        for case in cases
        if case.expected == "contradicts" and stance_of(case.text, cues) == "contradicts"
    )
    false_negative = sum(
        1
        for case in cases
        if case.expected == "contradicts" and stance_of(case.text, cues) != "contradicts"
    )
    false_positive = sum(
        1
        for case in cases
        if case.expected == "supports" and stance_of(case.text, cues) == "contradicts"
    )
    true_negative = sum(
        1
        for case in cases
        if case.expected == "supports" and stance_of(case.text, cues) != "contradicts"
    )
    positives = true_positive + false_negative
    predicted = true_positive + false_positive
    return {
        "cases": len(cases),
        "contradiction_recall": round(true_positive / positives, 4) if positives else 0.0,
        "contradiction_recall_ci95": list(wilson_interval(true_positive, positives)),
        "contradiction_precision": round(true_positive / predicted, 4) if predicted else 0.0,
        "true_positives": true_positive,
        "false_negatives": false_negative,
        "false_positives": false_positive,
        "true_negatives": true_negative,
    }
