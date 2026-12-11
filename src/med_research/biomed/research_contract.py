"""Pre-registered research contracts and an append-only claims ledger.

This is the trust layer for computational discovery (issue #92): before an
analysis runs, the question, falsifiable predictions, baseline, metrics and
controls are frozen into an immutable contract file. After the run, observed
metrics are appended to a claims ledger and the supported/refuted verdict is
derived *mechanically* from the pre-registered thresholds -- never chosen
after seeing the results.

Typical use::

    contract = HypothesisContract(
        title="Cross-disease transfer predicts held-out target associations",
        question="Does gene sharing across disease modules predict Open Targets?",
        predictions=[
            Prediction(
                statement="Mean precision@10 beats the frequency baseline",
                metric="precision_at_10_delta",
                direction="at_least",
                threshold=0.0,
            )
        ],
        baseline=Baseline(name="disease frequency", description="..."),
        metrics=[MetricSpec(name="precision_at_10_delta", definition="...")],
    )
    pre_register(contract, Path("data/reports/research/contracts"))
    ledger = ClaimsLedger(Path("data/reports/research/claims_ledger.jsonl"))
    ledger.append(contract, observed={"precision_at_10_delta": 0.04}, summary="...")

Contracts are immutable by construction: :func:`pre_register` refuses to
overwrite an existing file, and every ledger record stores the contract's
content hash so a later edit to the contract is detectable.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from med_research.timeutil import iso_utc, utc_now

__all__ = [
    "ArtifactRef",
    "Baseline",
    "ClaimRecord",
    "ClaimsLedger",
    "ClaimStatus",
    "Controls",
    "HypothesisContract",
    "MetricSpec",
    "Prediction",
    "PredictionOutcome",
    "artifact_ref",
    "evaluate_contract",
    "load_contract",
    "pre_register",
]

ClaimStatus = Literal["supported", "refuted", "inconclusive"]
PredictionDirection = Literal["at_least", "at_most"]

_CONTRACT_ID_PREFIX = "hyp_"


def _canonical_json(payload: Mapping[str, Any] | BaseModel) -> str:
    """Deterministic JSON used for hashing and on-disk contract files."""
    if isinstance(payload, BaseModel):
        payload = payload.model_dump(mode="json")
    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Prediction(BaseModel):
    """One falsifiable statement tied to a pre-registered metric."""

    model_config = ConfigDict(frozen=True)

    statement: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    direction: PredictionDirection
    threshold: float

    def upheld(self, value: float) -> bool:
        """Whether an observed metric value satisfies this prediction."""
        if self.direction == "at_least":
            return value >= self.threshold
        return value <= self.threshold


class Baseline(BaseModel):
    """The comparison the hypothesis must beat to be interesting."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    description: str = ""


class MetricSpec(BaseModel):
    """A metric that may be referenced by predictions and ledger records."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    unit: str = ""


class Controls(BaseModel):
    """Pre-declared controls that keep a result from being a vacuous positive."""

    model_config = ConfigDict(frozen=True)

    positive: str = ""
    negative: str = ""
    confounders: list[str] = Field(default_factory=list)


class HypothesisContract(BaseModel):
    """An immutable, pre-registered research question.

    Create it *before* running the analysis: the ledger's verdict is only as
    trustworthy as the contract's prior commitment to a metric and threshold.
    """

    model_config = ConfigDict(frozen=True)

    contract_id: str = Field(
        default_factory=lambda: f"{_CONTRACT_ID_PREFIX}{uuid.uuid4().hex[:12]}"
    )
    version: int = Field(default=1, ge=1)
    title: str = Field(min_length=1)
    question: str = Field(min_length=1)
    rationale: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    data_sources: list[str] = Field(default_factory=list)
    predictions: list[Prediction] = Field(min_length=1)
    baseline: Baseline
    metrics: list[MetricSpec] = Field(min_length=1)
    controls: Controls = Field(default_factory=Controls)
    analysis_plan: str = ""
    status: Literal["pre-registered"] = "pre-registered"

    @field_validator("contract_id")
    @classmethod
    def _validate_contract_id(cls, value: str) -> str:
        allowed = value.startswith(_CONTRACT_ID_PREFIX) and value[len(_CONTRACT_ID_PREFIX) :]
        if not allowed or not all(ch.isalnum() or ch in "_-" for ch in value.lower()):
            raise ValueError("contract_id must look like 'hyp_<alnum>[-_]...'")
        return value

    @model_validator(mode="after")
    def _cross_check_predictions(self) -> "HypothesisContract":
        metric_names = [m.name for m in self.metrics]
        if len(metric_names) != len(set(metric_names)):
            raise ValueError("metric names must be unique within a contract")
        unknown = sorted({p.metric for p in self.predictions} - set(metric_names))
        if unknown:
            raise ValueError(f"predictions reference undeclared metrics: {unknown}")
        return self

    def canonical_json(self) -> str:
        return _canonical_json(self)

    @property
    def content_hash(self) -> str:
        """SHA-256 over the canonical contract JSON (the pre-registration seal)."""
        return _sha256(self.canonical_json())

    def to_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def pre_register(contract: HypothesisContract, directory: Path) -> Path:
    """Persist ``contract`` as an immutable file and return its path.

    Raises :class:`FileExistsError` when that contract id/version is already
    registered: re-registering must create a new version, never overwrite the
    old commitment.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{contract.contract_id}.v{contract.version}.json"
    if path.exists():
        raise FileExistsError(f"contract already registered (immutable): {path}")
    path.write_text(contract.to_json(), encoding="utf-8", newline="\n")
    return path


def load_contract(path: Path) -> HypothesisContract:
    """Load a previously registered contract from disk.

    The file must be the canonical serialization written by
    :func:`pre_register`; hand-edits that change its shape are rejected.
    Detecting an edit that stays canonical is the claims ledger's job
    (:meth:`ClaimsLedger.verify` compares the recorded hash).
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    contract = HypothesisContract.model_validate(payload)
    if _canonical_json(payload) != contract.canonical_json():
        raise ValueError(f"contract file is not the canonical registered form: {path}")
    return contract


class PredictionOutcome(BaseModel):
    """The mechanical verdict for one prediction given observed metrics."""

    model_config = ConfigDict(frozen=True)

    statement: str
    metric: str
    direction: PredictionDirection
    threshold: float
    observed: Optional[float] = None
    upheld: Optional[bool] = None


class ArtifactRef(BaseModel):
    """A reproducibility pointer to a produced file."""

    model_config = ConfigDict(frozen=True)

    path: str
    sha256: str = ""
    description: str = ""


class ClaimRecord(BaseModel):
    """One ledger entry: a contract's outcome as actually measured."""

    model_config = ConfigDict(frozen=True)

    record_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    contract_id: str
    contract_hash: str
    recorded_at: datetime = Field(default_factory=utc_now)
    observed: dict[str, float] = Field(default_factory=dict)
    prediction_outcomes: list[PredictionOutcome] = Field(default_factory=list)
    status: ClaimStatus
    summary: str = Field(min_length=1)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


def evaluate_contract(
    contract: HypothesisContract, observed: Mapping[str, float]
) -> tuple[ClaimStatus, list[PredictionOutcome]]:
    """Derive the claim status from the contract's own thresholds.

    ``refuted`` wins over everything (a single failed prediction kills the
    claim), then ``inconclusive`` when a metric is missing, else ``supported``.
    """
    outcomes: list[PredictionOutcome] = []
    for prediction in contract.predictions:
        value = observed.get(prediction.metric)
        if value is None:
            outcomes.append(
                PredictionOutcome(
                    statement=prediction.statement,
                    metric=prediction.metric,
                    direction=prediction.direction,
                    threshold=prediction.threshold,
                )
            )
            continue
        outcomes.append(
            PredictionOutcome(
                statement=prediction.statement,
                metric=prediction.metric,
                direction=prediction.direction,
                threshold=prediction.threshold,
                observed=float(value),
                upheld=prediction.upheld(float(value)),
            )
        )
    if any(o.upheld is False for o in outcomes):
        status: ClaimStatus = "refuted"
    elif any(o.upheld is None for o in outcomes):
        status = "inconclusive"
    else:
        status = "supported"
    return status, outcomes


class ClaimsLedger:
    """Append-only JSONL ledger of measured claims.

    The ledger never rewrites history: :meth:`append` only adds lines, and
    :meth:`verify` re-checks every record against its contract hash and its
    own observed values.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def append(
        self,
        contract: HypothesisContract,
        observed: Mapping[str, float],
        summary: str,
        *,
        artifacts: Iterable[ArtifactRef] = (),
        limitations: Iterable[str] = (),
        recorded_at: Optional[datetime] = None,
    ) -> ClaimRecord:
        """Evaluate ``observed`` against ``contract`` and append the record."""
        status, outcomes = evaluate_contract(contract, observed)
        record = ClaimRecord(
            contract_id=contract.contract_id,
            contract_hash=contract.content_hash,
            recorded_at=recorded_at or utc_now(),
            observed={k: float(v) for k, v in observed.items()},
            prediction_outcomes=outcomes,
            status=status,
            summary=summary,
            artifacts=list(artifacts),
            limitations=list(limitations),
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(record.model_dump_json() + "\n")
        return record

    def records(self) -> list[ClaimRecord]:
        """Return every valid record, skipping corrupt lines."""
        if not self._path.exists():
            return []
        records: list[ClaimRecord] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                records.append(ClaimRecord.model_validate(json.loads(line)))
            except ValueError:
                continue
        return records

    def verify(self, contracts: Optional[Mapping[str, HypothesisContract]] = None) -> list[str]:
        """Return integrity problems; an empty list means the ledger is sound.

        ``contracts`` maps contract ids to loaded contracts. When given, each
        record's stored hash and status are re-derived from the contract.
        """
        problems: list[str] = []
        if not self._path.exists():
            return problems
        seen: set[str] = set()
        for line_no, line in enumerate(self._path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                record = ClaimRecord.model_validate(json.loads(line))
            except ValueError as exc:
                problems.append(f"line {line_no}: malformed record ({exc})")
                continue
            if record.record_id in seen:
                problems.append(f"line {line_no}: duplicate record id {record.record_id}")
            seen.add(record.record_id)
            if contracts is None:
                continue
            contract = contracts.get(record.contract_id)
            if contract is None:
                problems.append(f"line {line_no}: unknown contract {record.contract_id}")
                continue
            if record.contract_hash != contract.content_hash:
                problems.append(
                    f"line {line_no}: contract hash mismatch for {record.contract_id} "
                    "(contract was edited after the claim was recorded)"
                )
            derived, _ = evaluate_contract(contract, record.observed)
            if derived != record.status:
                problems.append(
                    f"line {line_no}: recorded status {record.status!r} does not match "
                    f"the pre-registered evaluation {derived!r}"
                )
        return problems

    def to_json(self) -> str:
        """Serialize the full ledger (useful for reports and diffs)."""
        records = [json.loads(r.model_dump_json()) for r in self.records()]
        return json.dumps(records, indent=2, sort_keys=True) + "\n"


def artifact_ref(path: Path, description: str = "") -> ArtifactRef:
    """Build an :class:`ArtifactRef` with a content hash when the file exists."""
    path = Path(path)
    digest = ""
    if path.is_file():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return ArtifactRef(path=str(path), sha256=digest, description=description)


def contract_timestamp(contract: HypothesisContract) -> str:
    """ISO-8601 rendering of the contract's creation time."""
    return iso_utc(contract.created_at)
