"""Human review state and the export/promotion gate for research contracts (#92).

The pre-registered contract and the claims ledger prove *what was predicted and
measured*. They deliberately do not record who reviewed it. This module adds
that layer without touching the contract schema: a contract's canonical JSON is
its pre-registration seal, so adding fields to it would invalidate every hash
already recorded in the claims ledger.

Review events live in their own append-only JSONL ledger, keyed by
``contract_id`` and the exact ``contract_hash`` they reviewed. The gate refuses
export or promotion unless the *latest* event is an approval of the *current*
contract hash by a declared human reviewer. A revision changes the hash and
therefore requires a fresh review; a rejection or supersession closes the gate
again. No autonomous publication path exists.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field

from med_research.biomed.research_contract import HypothesisContract
from med_research.timeutil import utc_now

__all__ = [
    "GateAction",
    "ReviewAction",
    "ReviewEvent",
    "ReviewGateError",
    "ReviewLedger",
    "require_human_approval",
]

ReviewAction = Literal["submitted", "approved", "rejected", "revision_requested", "superseded"]
GateAction = Literal["export", "promotion"]

#: Reviewer identities that mean "a process, not a person".
_AUTOMATION_REVIEWERS = frozenset(
    {"automation", "system", "agent", "llm", "bot", "openai", "claude", "pipeline"}
)


class ReviewGateError(RuntimeError):
    """Raised when export or promotion is attempted without a current approval."""


class ReviewEvent(BaseModel):
    """One human review decision on one contract revision."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    contract_id: str
    contract_hash: str
    action: ReviewAction
    reviewer: str = Field(min_length=1)
    rationale: str = ""
    recorded_at: datetime = Field(default_factory=utc_now)
    supersedes: Optional[str] = None


class ReviewLedger:
    """Append-only JSONL ledger of review events.

    Events are keyed by contract id and ordered by file position: the last
    event for a contract is its current state. Nothing is ever rewritten.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def append(
        self,
        contract: HypothesisContract,
        action: ReviewAction,
        reviewer: str,
        *,
        rationale: str = "",
        supersedes: Optional[str] = None,
    ) -> ReviewEvent:
        """Record one review action for ``contract``'s current revision."""
        event = ReviewEvent(
            contract_id=contract.contract_id,
            contract_hash=contract.content_hash,
            action=action,
            reviewer=reviewer,
            rationale=rationale,
            supersedes=supersedes,
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(event.model_dump_json() + "\n")
        return event

    def records(self) -> list[ReviewEvent]:
        """Return every valid event, skipping malformed lines."""
        if not self._path.exists():
            return []
        events: list[ReviewEvent] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(ReviewEvent.model_validate(json.loads(line)))
            except ValueError:
                continue
        return events

    def history(self, contract_id: str) -> list[ReviewEvent]:
        """Every event for one contract, in recorded order."""
        return [event for event in self.records() if event.contract_id == contract_id]

    def state_for(self, contract_id: str) -> Optional[ReviewEvent]:
        """The latest event for one contract (its current review state)."""
        history = self.history(contract_id)
        return history[-1] if history else None

    def is_approved(self, contract: HypothesisContract) -> bool:
        """True only when the latest event approves the current contract hash."""
        state = self.state_for(contract.contract_id)
        return bool(
            state
            and state.action == "approved"
            and state.contract_hash == contract.content_hash
            and state.reviewer.strip().lower() not in _AUTOMATION_REVIEWERS
        )

    def verify(self, contracts: Optional[Mapping[str, HypothesisContract]] = None) -> list[str]:
        """Return integrity problems; an empty list means the ledger is sound."""
        problems: list[str] = []
        if not self._path.exists():
            return problems
        seen: set[str] = set()
        known_ids: set[str] = set()
        for line_no, line in enumerate(self._path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                event = ReviewEvent.model_validate(json.loads(line))
            except ValueError as exc:
                problems.append(f"line {line_no}: malformed review record ({exc})")
                continue
            if event.event_id in seen:
                problems.append(f"line {line_no}: duplicate event id {event.event_id}")
            seen.add(event.event_id)
            known_ids.add(event.contract_id)
            if event.supersedes and event.supersedes not in seen:
                problems.append(f"line {line_no}: supersedes unknown event {event.supersedes}")
            if contracts is not None:
                contract = contracts.get(event.contract_id)
                if contract is None:
                    problems.append(
                        f"line {line_no}: review for unknown contract {event.contract_id}"
                    )
                elif event.contract_hash != contract.content_hash:
                    problems.append(
                        f"line {line_no}: review hash does not match contract "
                        f"{event.contract_id} (reviewed a different revision)"
                    )
        if contracts is not None:
            for contract_id in sorted(set(contracts) - known_ids):
                problems.append(f"contract {contract_id} has no review events")
        return problems


def require_human_approval(
    contract: HypothesisContract,
    ledger: ReviewLedger,
    *,
    action: GateAction,
) -> ReviewEvent:
    """Return the approving event or raise :class:`ReviewGateError`.

    This is the only sanctioned path to export or promotion. The reviewer field
    is a declared identity: automation placeholders are refused, but the ledger
    cannot prove who typed a name.
    """
    state = ledger.state_for(contract.contract_id)
    if state is None:
        raise ReviewGateError(
            f"{action} requires human review; no review event exists for {contract.contract_id}"
        )
    if state.contract_hash != contract.content_hash:
        raise ReviewGateError(
            f"{action} requires review of the current revision; the latest review "
            f"targets a different contract hash (revision needs a fresh review)"
        )
    if state.action != "approved":
        raise ReviewGateError(
            f"{action} requires an approved review; latest state is {state.action!r}"
        )
    if state.reviewer.strip().lower() in _AUTOMATION_REVIEWERS:
        raise ReviewGateError(
            f"{action} approval must be recorded by a human reviewer, not {state.reviewer!r}"
        )
    return state
