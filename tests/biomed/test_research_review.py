"""Unit tests for the human review gate on research contracts (#92)."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.biomed.research_contract import (
    Baseline,
    HypothesisContract,
    MetricSpec,
    Prediction,
)
from med_research.biomed.research_review import (
    ReviewGateError,
    ReviewLedger,
    require_human_approval,
)

pytestmark = pytest.mark.unit

FIXTURE = Path("tests/fixtures/research/review_events.jsonl")


def _contract(title: str = "Review me") -> HypothesisContract:
    return HypothesisContract(
        title=title,
        question="Does the review gate hold?",
        predictions=[Prediction(statement="x", metric="m", direction="at_least", threshold=0.0)],
        baseline=Baseline(name="none"),
        metrics=[MetricSpec(name="m", definition="metric")],
    )


def _ledger(tmp_path: Path) -> ReviewLedger:
    return ReviewLedger(tmp_path / "reviews.jsonl")


def test_creation_requires_review_before_export(tmp_path: Path):
    contract = _contract()
    with pytest.raises(ReviewGateError, match="no review event"):
        require_human_approval(contract, _ledger(tmp_path), action="export")


def test_submitted_is_not_approved(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "submitted", "reviewer-a")
    assert ledger.state_for(contract.contract_id).action == "submitted"
    assert not ledger.is_approved(contract)
    with pytest.raises(ReviewGateError, match="submitted"):
        require_human_approval(contract, ledger, action="promotion")


def test_approval_allows_export_and_promotion(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "approved", "reviewer-a", rationale="checked the artifact")
    assert require_human_approval(contract, ledger, action="export").action == "approved"
    assert require_human_approval(contract, ledger, action="promotion").action == "approved"
    assert ledger.is_approved(contract)


def test_rejection_after_approval_closes_the_gate(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "approved", "reviewer-a")
    ledger.append(contract, "rejected", "reviewer-a", rationale="cannot reproduce")
    with pytest.raises(ReviewGateError, match="rejected"):
        require_human_approval(contract, ledger, action="export")


def test_revision_needs_a_fresh_review(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "approved", "reviewer-a")
    revised = contract.model_copy(update={"title": "Changed after review"})
    assert revised.content_hash != contract.content_hash
    with pytest.raises(ReviewGateError, match="different contract hash"):
        require_human_approval(revised, ledger, action="export")
    ledger.append(revised, "approved", "reviewer-a")
    assert require_human_approval(revised, ledger, action="export")


def test_supersession_closes_the_gate(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    approved = ledger.append(contract, "approved", "reviewer-a")
    ledger.append(contract, "superseded", "reviewer-b", supersedes=approved.event_id)
    with pytest.raises(ReviewGateError, match="superseded"):
        require_human_approval(contract, ledger, action="export")


def test_automation_reviewer_is_refused(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "approved", "automation")
    assert not ledger.is_approved(contract)
    with pytest.raises(ReviewGateError, match="human reviewer"):
        require_human_approval(contract, ledger, action="export")


def test_fixture_replays_creation_revision_rejection_and_supersession():
    ledger = ReviewLedger(FIXTURE)
    events = ledger.records()
    assert [event.action for event in events] == [
        "submitted",
        "revision_requested",
        "submitted",
        "approved",
        "rejected",
        "superseded",
    ]
    assert ledger.state_for("hyp_fixture").action == "superseded"
    assert ledger.history("hyp_fixture")[3].action == "approved"


def test_verify_detects_hash_mismatch_and_malformed_lines(tmp_path: Path):
    contract = _contract()
    path = tmp_path / "reviews.jsonl"
    ledger = ReviewLedger(path)
    ledger.append(contract, "submitted", "reviewer-a")
    assert ledger.verify({contract.contract_id: contract}) == []

    revised = contract.model_copy(update={"title": "Revised"})
    problems = ledger.verify({contract.contract_id: revised})
    assert any("does not match contract" in problem for problem in problems)

    path.write_text(path.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8")
    assert any("malformed review record" in problem for problem in ledger.verify())


def test_verify_flags_unknown_supersession(tmp_path: Path):
    contract = _contract()
    ledger = _ledger(tmp_path)
    ledger.append(contract, "approved", "reviewer-a", supersedes="missing-event")
    assert any("supersedes unknown event" in problem for problem in ledger.verify())
