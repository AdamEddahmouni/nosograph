"""Contradiction engine over extracted evidence-workspace claims.

The workspace extraction already labels a claim's stance (``supports`` /
``contradicts``) and groups conflicts; this module turns that into reviewable,
ranked contradiction pairs:

- group claims by ``(subject_id, subject_type)``;
- a contradiction is a subject with at least one supporting and one
  contradicting claim;
- each side is summarized independently (claims, evidence, citations,
  confidence), and the pair is ranked by how well each side is independently
  sourced, how confident both sides are, and how many distinct sources the
  disagreement spans.

Only stance-bearing relationships (``supports`` / ``contradicts``) participate:
``associated_with`` and the other neutral relationships cannot disagree.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Iterable, Sequence

from med_research.pipeline.evidence_workspace.schemas import Claim

__all__ = [
    "Contradiction",
    "ContradictionSide",
    "find_contradictions",
    "summarize_contradictions",
]

_SUPPORTING = "supports"
_CONTRADICTING = "contradicts"


@dataclass(frozen=True)
class ContradictionSide:
    """One stance's aggregate for a contested subject."""

    claim_ids: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    mean_confidence: float = 0.0
    extraction_methods: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Contradiction:
    """A contested subject with both stances summarized and ranked."""

    subject_id: str
    subject_type: str
    subject_name: str
    supporting: ContradictionSide
    contradicting: ContradictionSide
    independent_sources: int
    weaker_side_sources: int
    score: float
    rank_reason: str

    def to_dict(self) -> dict:
        return asdict(self)


def _source_key(citation: dict) -> str:
    """A source is identified by its source name plus native record id."""
    source = str(citation.get("source") or "").strip().lower()
    native = str(citation.get("native_id") or "").strip()
    if native:
        return f"{source}:{native}"
    url = str(citation.get("url") or "").strip()
    return url or f"{source}:{citation.get('title', '')}"


def _side(claims: Sequence[Claim]) -> ContradictionSide:
    sources: list[str] = []
    citations: list[dict] = []
    evidence_ids: list[str] = []
    for claim in claims:
        for evidence_id in claim.evidence_ids:
            if evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
        for citation in claim.citations:
            payload = (
                citation.model_dump(mode="json")
                if hasattr(citation, "model_dump")
                else dict(citation)
            )
            key = _source_key(payload)
            if key not in sources:
                sources.append(key)
                citations.append(payload)
    confidence = (
        round(sum(claim.confidence for claim in claims) / len(claims), 4) if claims else 0.0
    )
    return ContradictionSide(
        claim_ids=sorted(claim.claim_id for claim in claims),
        evidence_ids=evidence_ids,
        sources=sources,
        citations=citations,
        mean_confidence=confidence,
        extraction_methods=sorted({claim.extraction_method for claim in claims}),
    )


def find_contradictions(claims: Iterable[Claim]) -> list[Contradiction]:
    """Return ranked contradiction pairs for every contested subject.

    Score (higher is stronger)::

        weaker_side_sources * 2 + mean_confidence + 0.1 * independent_sources

    where ``weaker_side_sources`` is the number of distinct sources on the
    less-supported stance, ``mean_confidence`` averages both sides' mean
    confidence, and ``independent_sources`` counts distinct sources overall.
    Ties break on subject id for determinism.
    """
    grouped: dict[tuple[str, str], dict[str, list[Claim]]] = {}
    for claim in claims:
        if claim.relationship not in (_SUPPORTING, _CONTRADICTING):
            continue
        key = (claim.subject_id, claim.subject_type)
        grouped.setdefault(key, {_SUPPORTING: [], _CONTRADICTING: []})[claim.relationship].append(
            claim
        )

    contradictions: list[Contradiction] = []
    for (subject_id, subject_type), stances in grouped.items():
        supporting = stances[_SUPPORTING]
        contradicting = stances[_CONTRADICTING]
        if not supporting or not contradicting:
            continue
        support_side = _side(supporting)
        contradict_side = _side(contradicting)
        independent = len(set(support_side.sources) | set(contradict_side.sources))
        weaker = min(len(support_side.sources), len(contradict_side.sources))
        mean_confidence = round(
            (support_side.mean_confidence + contradict_side.mean_confidence) / 2, 4
        )
        score = round(weaker * 2 + mean_confidence + 0.1 * independent, 4)
        subject_name = supporting[0].subject_name
        contradictions.append(
            Contradiction(
                subject_id=subject_id,
                subject_type=subject_type,
                subject_name=subject_name,
                supporting=support_side,
                contradicting=contradict_side,
                independent_sources=independent,
                weaker_side_sources=weaker,
                score=score,
                rank_reason=(
                    f"{len(supporting)} supporting vs {len(contradicting)} contradicting "
                    f"claim(s) across {independent} distinct source(s)"
                ),
            )
        )
    contradictions.sort(key=lambda item: (-item.score, item.subject_id))
    return contradictions


def summarize_contradictions(contradictions: Sequence[Contradiction]) -> dict:
    """Aggregate counts for reports and contracts."""
    by_type: dict[str, int] = {}
    for contradiction in contradictions:
        by_type[contradiction.subject_type] = by_type.get(contradiction.subject_type, 0) + 1
    scores = [c.score for c in contradictions]
    return {
        "total": len(contradictions),
        "by_subject_type": dict(sorted(by_type.items())),
        "max_score": round(max(scores), 4) if scores else 0.0,
        "mean_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
        "subjects": [c.subject_id for c in contradictions],
        "min_weaker_side_sources": (
            min(c.weaker_side_sources for c in contradictions) if contradictions else 0
        ),
    }
