"""Unit tests for the contradiction engine over workspace claims."""

from __future__ import annotations

import pytest

from med_research.pipeline.evidence_workspace.contradictions import (
    find_contradictions,
    summarize_contradictions,
)
from med_research.pipeline.evidence_workspace.extraction import extract_claims
from med_research.pipeline.evidence_workspace.schemas import Claim, EvidenceRecord

pytestmark = pytest.mark.unit


def _citation(native_id: str, source: str = "pubmed") -> dict:
    return {
        "source": source,
        "native_id": native_id,
        "title": f"Study {native_id}",
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{native_id}/",
        "published_date": None,
    }


def _claim(
    subject: str,
    relationship: str,
    native_id: str,
    *,
    subject_type: str = "drug",
    confidence: float = 0.8,
    claim_id: str | None = None,
) -> Claim:
    return Claim(
        claim_id=claim_id or f"{subject}:{relationship}:{native_id}",
        subject_id=subject,
        subject_type=subject_type,  # type: ignore[arg-type]
        subject_name=subject.upper(),
        relationship=relationship,  # type: ignore[arg-type]
        text=f"{subject} {relationship} in study {native_id}",
        evidence_ids=[f"ev:{native_id}"],
        citations=[_citation(native_id)],  # type: ignore[list-item]
        confidence=confidence,
        extraction_method="rules",
    )


def test_finds_contradiction_with_both_stances():
    claims = [
        _claim("baricitinib", "supports", "1"),
        _claim("baricitinib", "contradicts", "2"),
    ]
    contradictions = find_contradictions(claims)
    assert len(contradictions) == 1
    found = contradictions[0]
    assert found.subject_id == "baricitinib"
    assert found.supporting.sources == ["pubmed:1"]
    assert found.contradicting.sources == ["pubmed:2"]
    assert found.independent_sources == 2


def test_single_stance_is_not_a_contradiction():
    claims = [_claim("drug_a", "supports", "1"), _claim("drug_a", "supports", "2")]
    assert find_contradictions(claims) == []


def test_neutral_relationships_are_ignored():
    claims = [
        _claim("gene_x", "associated_with", "1", subject_type="target"),
        _claim("gene_x", "contradicts", "2", subject_type="target"),
    ]
    assert find_contradictions(claims) == []


def test_same_source_is_not_independent():
    claims = [
        _claim("drug_b", "supports", "7"),
        _claim("drug_b", "contradicts", "7"),
    ]
    found = find_contradictions(claims)[0]
    assert found.independent_sources == 1
    assert found.weaker_side_sources == 1


def test_better_sourced_contradiction_ranks_first():
    claims = [
        _claim("weak", "supports", "1"),
        _claim("weak", "contradicts", "2"),
        _claim("strong", "supports", "3"),
        _claim("strong", "supports", "4"),
        _claim("strong", "contradicts", "5"),
        _claim("strong", "contradicts", "6"),
    ]
    ordered = find_contradictions(claims)
    assert [c.subject_id for c in ordered] == ["strong", "weak"]


def test_order_is_deterministic_on_ties():
    claims = [
        _claim("b", "supports", "1"),
        _claim("b", "contradicts", "2"),
        _claim("a", "supports", "3"),
        _claim("a", "contradicts", "4"),
    ]
    assert [c.subject_id for c in find_contradictions(claims)] == ["a", "b"]


def test_summary_counts_by_subject_type():
    claims = [
        _claim("drug_c", "supports", "1"),
        _claim("drug_c", "contradicts", "2"),
        _claim("gene_y", "supports", "3", subject_type="target"),
        _claim("gene_y", "contradicts", "4", subject_type="target"),
    ]
    summary = summarize_contradictions(find_contradictions(claims))
    assert summary["total"] == 2
    assert summary["by_subject_type"] == {"drug": 1, "target": 1}
    assert summary["min_weaker_side_sources"] == 1


def test_end_to_end_with_extracted_claims():
    def record(evidence_id: str, text: str) -> EvidenceRecord:
        return EvidenceRecord(
            evidence_id=evidence_id,
            source="pubmed",
            native_id=evidence_id,
            title="SLE evidence",
            url=f"https://pubmed.ncbi.nlm.nih.gov/{evidence_id}/",
            snippet=text,
            evidence_type="RCT",
        )

    result = extract_claims(
        [
            record("1", "Baricitinib improved SLE disease activity."),
            record("2", "Baricitinib failed to improve SLE disease activity."),
        ],
        "sle",
        enable_llm=False,
    )
    contradictions = find_contradictions(result.claims)
    subjects = {c.subject_id for c in contradictions}
    assert "baricitinib" in subjects
    baricitinib = next(c for c in contradictions if c.subject_id == "baricitinib")
    assert baricitinib.independent_sources >= 2
