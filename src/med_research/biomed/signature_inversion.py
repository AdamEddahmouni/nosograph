"""Drug repurposing by signature inversion.

Pure helpers for discovery item 2 (#91). A drug's mechanism has a direction
(an inhibitor lowers its target, an agonist raises it); a disease signature
has a direction too (up- or down-regulated genes). A drug *inverts* the
signature when its action opposes the disease's direction on a gene it hits:

    disease gene up   + drug inhibits target  -> reversal (+)
    disease gene up   + drug activates target -> exacerbation (-)
    disease gene down + drug activates target -> reversal (+)
    disease gene down + drug inhibits target  -> exacerbation (-)

The leave-one-out evaluation asks whether drugs with a known indication for a
disease invert that disease's signature better than drugs indicated for other
diseases -- an honest enrichment number (AUC + permutation p-value) before any
new candidate is trusted.

Network access belongs to the caller (``scripts/run_repurposing_inversion.py``).
"""

from __future__ import annotations

import random
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

__all__ = [
    "DiseaseRepurposingResult",
    "action_direction",
    "auc",
    "direction_coverage",
    "evaluate_repurposing",
    "inversion_score",
    "inversion_score_structured",
    "permutation_p_value",
    "phase_weight",
    "resolve_target_actions",
]

_INHIBITORY = re.compile(
    r"\b(?:inhibitors?|antagonists?|blockers?|suppressors?|degraders?|neutralizers?)\b"
)
_ACTIVATING = re.compile(r"\b(?:agonists?|activators?|inducers?|stimulators?|openers?)\b")


def action_direction(mechanism: str) -> int:
    """Return -1 for inhibitory mechanisms, +1 for activating ones, 0 if unknown.

    ``inverse agonist`` is inhibitory even though it contains ``agonist``, and
    matching is word-bounded so ``antagonist`` is never read as an agonist.
    Inhibitory terms win when both appear. Ambiguous descriptors (e.g.
    ``binding agent``) stay 0 and contribute no score rather than a guessed
    direction.
    """
    text = (mechanism or "").lower()
    if not text:
        return 0
    if "inverse agonist" in text:
        return -1
    if _INHIBITORY.search(text):
        return -1
    if _ACTIVATING.search(text):
        return 1
    return 0


_PHASE_WEIGHTS: dict[str, float] = {
    "APPROVED": 1.0,
    "PHASE_4": 1.0,
    "PHASE_3": 0.9,
    "PHASE_2": 0.75,
    "PHASE_1": 0.6,
}

_CLAUSE_SPLIT = re.compile(r"[;,]|\band\b", re.IGNORECASE)
_PHASE_SEPARATOR = re.compile(r"[\s-]+")


def phase_weight(phase: str | None) -> float:
    """Development-phase discount in [0.6, 1.0]; an unknown phase is neutral."""
    key = _PHASE_SEPARATOR.sub("_", (phase or "").strip().upper())
    return _PHASE_WEIGHTS.get(key, 1.0)


def resolve_target_actions(mechanism: str, targets: Iterable[str]) -> dict[str, int]:
    """Attribute a direction to each target that the mechanism text names.

    The text is split into clauses; a clause's direction applies to the targets
    whose symbol occurs in that clause. A target never named keeps an unknown
    action instead of inheriting another target's direction. When no target is
    named at all, the whole-text direction is applied to every target as a
    documented fallback (the pre-existing behavior).
    """
    target_set = {str(target).upper() for target in targets if str(target).strip()}
    actions: dict[str, int] = {}
    for clause in _CLAUSE_SPLIT.split(mechanism or ""):
        direction = action_direction(clause)
        if direction == 0:
            continue
        upper = clause.upper()
        for target in target_set:
            if target in upper:
                actions.setdefault(target, direction)
    if not actions:
        fallback = action_direction(mechanism)
        if fallback:
            actions = {target: fallback for target in target_set}
    return actions


def inversion_score(
    targets: Iterable[str],
    mechanism: str,
    signature: Mapping[str, Mapping[str, Any]],
) -> float:
    """Directional reversal score of one drug against one disease signature.

    ``signature`` maps gene -> ``{"direction": "upregulated"|"downregulated",
    "confidence": float}`` (as produced by the consensus tables). Targets with
    an unknown action direction or absent from the signature contribute 0.
    """
    direction = action_direction(mechanism)
    if direction == 0:
        return 0.0
    score = 0.0
    for target in {str(t).upper() for t in targets}:
        entry = signature.get(target)
        if not entry:
            continue
        confidence = float(entry.get("confidence") or 0.0)
        if str(entry.get("direction") or "") == "upregulated":
            score += -direction * confidence
        else:
            score += direction * confidence
    return round(score, 4)


def inversion_score_structured(
    targets: Iterable[str],
    mechanism: str,
    signature: Mapping[str, Mapping[str, Any]],
    *,
    phase: str | None = None,
) -> float:
    """Inversion score with per-target actions and a development-phase weight.

    Same sign convention as :func:`inversion_score`; confidence is multiplied by
    :func:`phase_weight` so an early-phase mechanism counts less than an
    approved one, and only targets with a resolved action contribute.
    """
    actions = resolve_target_actions(mechanism, targets)
    if not actions:
        return 0.0
    weight = phase_weight(phase)
    score = 0.0
    for target, direction in actions.items():
        entry = signature.get(target)
        if not entry:
            continue
        confidence = float(entry.get("confidence") or 0.0) * weight
        if str(entry.get("direction") or "") == "upregulated":
            score += -direction * confidence
        else:
            score += direction * confidence
    return round(score, 4)


def direction_coverage(drug_profiles: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """Fraction of drug-target pairs whose action is explicitly resolved."""
    pairs = 0
    resolved = 0
    for profile in drug_profiles.values():
        targets = [str(t).upper() for t in profile.get("targets") or []]
        actions = resolve_target_actions(str(profile.get("mechanism") or ""), targets)
        pairs += len(targets)
        resolved += sum(1 for target in targets if target in actions)
    return {
        "target_pairs": pairs,
        "resolved_pairs": resolved,
        "resolved_fraction": round(resolved / pairs, 4) if pairs else 0.0,
    }


def _average_ranks(values: Sequence[float]) -> list[float]:
    """Ranks with ties sharing their average rank (1-based)."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2 + 1
        for offset in range(position, end + 1):
            ranks[order[offset]] = average
        position = end + 1
    return ranks


def auc(scores: Mapping[str, float], positives: Iterable[str]) -> float:
    """Area under the ROC curve of ``scores`` separating positives (ties-aware).

    Returns 0.5 when one class is empty (no discriminative evidence).
    """
    positive_set = set(positives) & set(scores)
    negatives = set(scores) - positive_set
    if not positive_set or not negatives:
        return 0.5
    ids = sorted(scores)
    ranks = _average_ranks([scores[key] for key in ids])
    rank_by_id = dict(zip(ids, ranks, strict=True))
    n_pos, n_neg = len(positive_set), len(negatives)
    rank_sum = sum(rank_by_id[key] for key in positive_set)
    return (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def permutation_p_value(
    scores: Mapping[str, float],
    positives: Iterable[str],
    *,
    permutations: int,
    seed: int,
) -> float:
    """One-sided p-value for the observed AUC under a label permutation null."""
    if permutations < 1:
        raise ValueError("permutations must be at least 1")
    positive_list = sorted(set(positives) & set(scores))
    if not positive_list:
        return 1.0
    observed = auc(scores, positive_list)
    ids = sorted(scores)
    rng = random.Random(seed)
    hits = 0
    for _ in range(permutations):
        sample = set(rng.sample(ids, len(positive_list)))
        if auc(scores, sample) >= observed:
            hits += 1
    return (1 + hits) / (1 + permutations)


@dataclass(frozen=True)
class DiseaseRepurposingResult:
    """One disease's leave-one-out repurposing enrichment."""

    disease_id: str
    positives: int
    negatives: int
    auc: float
    p_value: float
    precision_at_k: float
    top_drug: str
    top_drug_known: bool
    top_drug_mechanism: str = ""
    nominated: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_repurposing(
    drug_profiles: Mapping[str, Mapping[str, Any]],
    signatures: Mapping[str, Mapping[str, Mapping[str, Any]]],
    indications: Mapping[str, set[str]],
    *,
    permutations: int = 500,
    seed: int = 0,
    k: int = 5,
    scorer: Callable[[Mapping[str, Any], Mapping[str, Mapping[str, Any]]], float] | None = None,
) -> dict[str, Any]:
    """Leave-one-out evaluation of signature inversion against known indications.

    ``drug_profiles`` maps drug id -> ``{"targets": [...], "mechanism": str}``;
    ``signatures`` maps disease -> consensus signature; ``indications`` maps
    disease -> drug ids known for it. Diseases need at least two positives and
    two negatives to be evaluated. ``scorer`` overrides the per-drug score
    (default: :func:`inversion_score`) so a structured variant can be evaluated
    under the identical leave-one-out design.
    """
    scores: dict[str, dict[str, float]] = {}
    for disease_id, signature in signatures.items():
        scores[disease_id] = {
            drug_id: (
                scorer(profile, signature)
                if scorer is not None
                else inversion_score(
                    profile.get("targets") or [],
                    str(profile.get("mechanism") or ""),
                    signature,
                )
            )
            for drug_id, profile in drug_profiles.items()
        }

    per_disease: list[DiseaseRepurposingResult] = []
    for disease_id in sorted(indications):
        if disease_id not in scores:
            continue
        positives = set(indications[disease_id]) & set(drug_profiles)
        negatives = set(drug_profiles) - positives
        if len(positives) < 2 or len(negatives) < 2:
            continue
        disease_scores = scores[disease_id]
        ranked = sorted(disease_scores.items(), key=lambda item: (-item[1], item[0]))
        top_k = [drug for drug, _ in ranked[:k]]
        top_drug = ranked[0][0] if ranked else ""
        per_disease.append(
            DiseaseRepurposingResult(
                disease_id=disease_id,
                positives=len(positives),
                negatives=len(negatives),
                auc=round(auc(disease_scores, positives), 4),
                p_value=round(
                    permutation_p_value(
                        disease_scores, positives, permutations=permutations, seed=seed
                    ),
                    4,
                ),
                precision_at_k=round(sum(drug in positives for drug in top_k) / len(top_k), 4)
                if top_k
                else 0.0,
                top_drug=top_drug,
                top_drug_known=top_drug in positives,
                top_drug_mechanism=str((drug_profiles.get(top_drug) or {}).get("mechanism") or ""),
                nominated=[drug for drug in top_k if drug not in positives],
            )
        )

    evaluated = len(per_disease)
    aggregate = {
        "evaluated_diseases": evaluated,
        "drugs": len(drug_profiles),
        "mean_auc": round(sum(r.auc for r in per_disease) / evaluated, 4) if evaluated else 0.0,
        "fraction_significant": (
            round(sum(r.p_value <= 0.05 for r in per_disease) / evaluated, 4) if evaluated else 0.0
        ),
        "mean_precision_at_k": (
            round(sum(r.precision_at_k for r in per_disease) / evaluated, 4) if evaluated else 0.0
        ),
        "top1_positive_fraction": (
            round(sum(r.top_drug_known for r in per_disease) / evaluated, 4) if evaluated else 0.0
        ),
    }
    return {"per_disease": [r.to_dict() for r in per_disease], "aggregate": aggregate}
