"""Unit tests for the pre-registered research contract and claims ledger."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from med_research.biomed.research_contract import (
    Baseline,
    ClaimsLedger,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    evaluate_contract,
    load_contract,
    pre_register,
)

pytestmark = pytest.mark.unit


def _contract(**overrides) -> HypothesisContract:
    payload = dict(
        title="Transfer predicts held-out associations",
        question="Does cross-disease sharing predict external positives?",
        predictions=[
            Prediction(
                statement="precision beats baseline",
                metric="delta",
                direction="at_least",
                threshold=0.0,
            ),
            Prediction(
                statement="p-value is small",
                metric="p_value",
                direction="at_most",
                threshold=0.05,
            ),
        ],
        baseline=Baseline(name="frequency"),
        metrics=[
            MetricSpec(name="delta", definition="precision minus baseline"),
            MetricSpec(name="p_value", definition="permutation p-value"),
        ],
        controls=Controls(negative="shuffled labels"),
    )
    payload.update(overrides)
    return HypothesisContract(**payload)


def test_contract_rejects_prediction_with_undeclared_metric():
    with pytest.raises(ValidationError, match="undeclared metrics"):
        _contract(
            predictions=[
                Prediction(statement="x", metric="not_declared", direction="at_least", threshold=0)
            ]
        )


def test_contract_rejects_duplicate_metric_names():
    with pytest.raises(ValidationError, match="unique"):
        _contract(
            metrics=[
                MetricSpec(name="delta", definition="a"),
                MetricSpec(name="delta", definition="b"),
            ]
        )


def test_contract_is_immutable():
    contract = _contract()
    with pytest.raises(ValidationError):
        contract.title = "changed"  # type: ignore[misc]


def test_content_hash_is_stable_and_sensitive():
    contract = _contract()
    same = contract.model_copy()
    assert contract.content_hash == same.content_hash
    changed = contract.model_copy(update={"title": "different"})
    assert changed.content_hash != contract.content_hash


def test_pre_register_refuses_to_overwrite(tmp_path: Path):
    contract = _contract()
    path = pre_register(contract, tmp_path)
    assert path.exists()
    with pytest.raises(FileExistsError):
        pre_register(contract, tmp_path)


def test_load_contract_round_trips(tmp_path: Path):
    contract = _contract()
    path = pre_register(contract, tmp_path)
    loaded = load_contract(path)
    assert loaded.content_hash == contract.content_hash


def test_load_contract_rejects_non_canonical_file(tmp_path: Path):
    path = pre_register(_contract(), tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["audit_note"] = "smuggled after registration"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="not the canonical registered form"):
        load_contract(path)


def test_evaluate_supported_when_all_predictions_hold():
    status, outcomes = evaluate_contract(_contract(), {"delta": 0.1, "p_value": 0.01})
    assert status == "supported"
    assert all(o.upheld for o in outcomes)


def test_evaluate_refuted_wins_over_missing():
    status, outcomes = evaluate_contract(_contract(), {"delta": -0.1})
    assert status == "refuted"
    assert [o.upheld for o in outcomes] == [False, None]


def test_evaluate_inconclusive_when_metric_missing():
    status, _ = evaluate_contract(_contract(), {"delta": 0.1})
    assert status == "inconclusive"


def test_ledger_append_and_records(tmp_path: Path):
    contract = _contract()
    ledger = ClaimsLedger(tmp_path / "ledger.jsonl")
    record = ledger.append(
        contract, {"delta": 0.2, "p_value": 0.01}, summary="all predictions held"
    )
    assert record.status == "supported"
    assert [r.record_id for r in ledger.records()] == [record.record_id]
    assert ledger.verify({contract.contract_id: contract}) == []


def test_ledger_verify_detects_status_tampering(tmp_path: Path):
    contract = _contract()
    ledger = ClaimsLedger(tmp_path / "ledger.jsonl")
    ledger.append(contract, {"delta": -1.0, "p_value": 0.5}, summary="refuted")
    path = ledger.path
    record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    record["status"] = "supported"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    problems = ledger.verify({contract.contract_id: contract})
    assert any("does not match the pre-registered evaluation" in p for p in problems)


def test_ledger_verify_detects_contract_hash_mismatch(tmp_path: Path):
    contract = _contract()
    ledger = ClaimsLedger(tmp_path / "ledger.jsonl")
    ledger.append(contract, {"delta": 0.2, "p_value": 0.01}, summary="ok")
    edited = contract.model_copy(update={"title": "edited"})
    problems = ledger.verify({contract.contract_id: edited})
    assert any("contract hash mismatch" in p for p in problems)


def test_ledger_verify_reports_malformed_lines(tmp_path: Path):
    path = tmp_path / "ledger.jsonl"
    path.write_text("{not json\n", encoding="utf-8")
    problems = ClaimsLedger(path).verify()
    assert problems and "malformed record" in problems[0]
