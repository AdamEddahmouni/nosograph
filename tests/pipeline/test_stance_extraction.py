"""Unit tests for stance extraction recall (#201)."""

from __future__ import annotations

import pytest

from med_research.pipeline.evidence_workspace.extraction import (
    CONTRADICTION_TERMS,
    LEGACY_CONTRADICTION_TERMS,
    entity_stance,
    extract_claims,
    stance_of,
)
from med_research.pipeline.evidence_workspace.schemas import EvidenceRecord
from med_research.pipeline.evidence_workspace.stance_benchmark import (
    evaluate_stance,
    wilson_interval,
)

pytestmark = pytest.mark.unit


def _record(text: str) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id="pmid:201",
        source="pubmed",
        native_id="201",
        title="Stance study",
        url="https://pubmed.ncbi.nlm.nih.gov/201/",
        snippet=text,
        evidence_type="RCT",
    )


def test_expanded_cues_improve_contradiction_recall():
    before = evaluate_stance(cues=LEGACY_CONTRADICTION_TERMS)
    after = evaluate_stance(cues=CONTRADICTION_TERMS)
    assert after["contradiction_recall"] > before["contradiction_recall"]
    assert after["contradiction_recall"] >= 0.9
    assert after["contradiction_precision"] >= 0.9
    low, high = after["contradiction_recall_ci95"]
    assert 0.0 <= low <= after["contradiction_recall"] <= high <= 1.0


def test_wilson_interval_bounds_and_empty():
    low, high = wilson_interval(10, 10)
    assert low == pytest.approx(0.7225, abs=1e-3)
    assert high == 1.0
    assert wilson_interval(0, 0) == (0.0, 1.0)
    low, high = wilson_interval(4, 10)
    assert 0.0 < low < 0.4 < high < 1.0


def test_entity_stance_is_scoped_to_the_mentioning_sentence():
    text = "Belimumab improved disease activity. In contrast, rituximab failed to reduce flares."
    assert entity_stance(text, {"belimumab"}) == "supports"
    assert entity_stance(text, {"rituximab"}) == "contradicts"


def test_end_to_end_negative_language_creates_contradiction_claim():
    result = extract_claims(
        [_record("Baricitinib showed no benefit over placebo.")], "sle", enable_llm=False
    )
    claim = next(claim for claim in result.claims if claim.subject_id == "baricitinib")
    assert claim.relationship == "contradicts"


def test_stance_of_defaults_to_supports():
    assert stance_of("The drug improved outcomes.") == "supports"
