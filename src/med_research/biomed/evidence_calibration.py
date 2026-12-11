"""Calibration of the evidence-quality heuristic (NosoVolution NV-3).

Pre-registered in ``hyp_nv_evidence_calibration``. The heuristic in
:mod:`med_research.biomed.evidence_quality` returns typed dimensions, not a
scalar. The contract nonetheless scores each record, so this module defines an
explicit **score protocol**: a monotone summary of the existing dimensions only.
No new classifier is introduced, and every unknown dimension maps to 0.6 so the
all-unknown record reproduces the contract's conservative baseline exactly.

The benchmark is synthetic and adjudicated: each case is a ``ClaimEvidence``
whose metadata is typical of a design class, and the adjudicated quality score
is fixed per class before any case is scored. The heuristic never sees the
adjudicated label.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Sequence
from uuid import UUID, uuid5

from med_research.biomed.evidence_quality import EvidenceQuality, derive_evidence_quality
from med_research.biomed.models import ClaimEvidence, EvidenceDirection
from med_research.biomed.signature_inversion import auc

__all__ = [
    "ADJUDICATED_SCORES",
    "DIMENSION_ORDINALS",
    "CalibrationCase",
    "CalibrationMetrics",
    "DesignLabel",
    "build_benchmark",
    "calibration_metrics",
    "heuristic_score",
]

DesignLabel = Literal[
    "regulatory_label",
    "phase3_rct",
    "observational_cohort",
    "preprint",
    "case_report",
]

DESIGN_ORDER: tuple[DesignLabel, ...] = (
    "regulatory_label",
    "phase3_rct",
    "observational_cohort",
    "preprint",
    "case_report",
)

#: Adjudicated quality per design class, fixed before scoring.
ADJUDICATED_SCORES: dict[DesignLabel, float] = {
    "regulatory_label": 0.95,
    "phase3_rct": 0.90,
    "observational_cohort": 0.70,
    "preprint": 0.40,
    "case_report": 0.30,
}

ADJUDICATION_RATIONALE: dict[DesignLabel, str] = {
    "regulatory_label": "Authoritative for approved labeling, not for efficacy beyond its studies.",
    "phase3_rct": "Randomized controlled design with a pre-specified primary analysis.",
    "observational_cohort": "Longitudinal but non-randomized; confounding is possible.",
    "preprint": "Not peer reviewed; methods and analysis may change.",
    "case_report": "Single patient, no control, no generalizable effect estimate.",
}

#: Designs adjudicated as strong / weak for discrimination.
STRONG_DESIGNS: frozenset[str] = frozenset(
    {"regulatory_label", "phase3_rct", "observational_cohort"}
)
WEAK_DESIGNS: frozenset[str] = frozenset({"preprint", "case_report"})

#: Ordinal value per categorical dimension value. ``unknown`` is always 0.6 so
#: the all-unknown record equals the contract's baseline score.
DIMENSION_ORDINALS: dict[str, dict[str, float]] = {
    "study_design": {
        "rct": 1.0,
        "cohort": 0.85,
        "review": 0.80,
        "case_control": 0.75,
        "case_series": 0.45,
        "unknown": 0.6,
    },
    "species_context": {
        "human": 1.0,
        "animal": 0.45,
        "in_vitro": 0.35,
        "computational": 0.30,
        "unknown": 0.6,
    },
    "statistical_quality": {"high": 1.0, "medium": 0.75, "low": 0.35, "unknown": 0.6},
    "sample_size_context": {"known": 0.9, "unknown": 0.6, "not_available": 0.3},
    "human_review": {"expert": 1.0, "community": 0.75, "none": 0.45, "unknown": 0.6},
    "source_quality": {"curated": 1.0, "imported": 0.7, "generated": 0.35, "unknown": 0.6},
    "replication": {"replicated": 1.0, "single_study": 0.55, "unknown": 0.6},
    "directness": {"direct": 0.9, "indirect": 0.45, "unknown": 0.6},
}

SCORE_PROTOCOL = (
    "Mean of the ordinal values of eight existing EvidenceQuality dimensions "
    "(study_design, species_context, statistical_quality, sample_size_context, "
    "human_review, source_quality, replication, directness). Unknown = 0.6. "
    "This is a monotone summary of the existing heuristic, not a new classifier."
)

_FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)


def heuristic_score(quality: EvidenceQuality) -> float:
    """Scalarize one heuristic output under :data:`SCORE_PROTOCOL`."""
    values = [
        ordinals.get(str(getattr(quality, dimension)), 0.6)
        for dimension, ordinals in DIMENSION_ORDINALS.items()
    ]
    return round(sum(values) / len(values), 4)


def _uuid(*parts: str) -> UUID:
    return uuid5(UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8"), "|".join(parts))


def _evidence(design: DesignLabel, index: int, rng: random.Random) -> ClaimEvidence:
    evidence_type = "unspecified"
    population: str | None = None
    sample_size: int | None = None
    rationale: str | None = None
    snippet: str | None = None
    curator: str | None = None
    extraction_method: str | None = "import"

    if design == "regulatory_label":
        evidence_type = ["FDA label", "EMA SmPC", "regulatory label"][index % 3]
        population = ["adults with the labeled indication", "patients", "pediatric patients"][
            index % 3
        ]
        rationale = "Approved prescribing information for the labeled indication."
        snippet = "Indicated for the treatment of the disease."
        curator = "regulatory-expert" if index % 2 == 0 else None
        extraction_method = "manual"
    elif design == "phase3_rct":
        evidence_type = [
            "phase 3 RCT",
            "randomized controlled trial",
            "phase III randomized trial",
        ][index % 3]
        population = "adult patients"
        sample_size = 300 + 50 * index + rng.randint(0, 20)
        rationale = "Randomized, double-blind, placebo-controlled."
        snippet = ["p < 0.001", "95% confidence interval", "statistically significant"][index % 3]
    elif design == "observational_cohort":
        evidence_type = [
            "observational cohort",
            "prospective cohort study",
            "retrospective cohort",
        ][index % 3]
        population = "patients"
        sample_size = 150 + 25 * index + rng.randint(0, 10)
        snippet = ["95% confidence interval", "statistically significant", ""][index % 3]
    elif design == "preprint":
        evidence_type = "preprint"
        population = ["patients", "cell culture", "mice"][index % 3]
        sample_size = [None, 20, 100][index % 3]
        snippet = [
            "We observed a significant association.",
            "No p-values are reported.",
            "p < 0.05",
        ][index % 3]
        extraction_method = "llm-extract"
    else:
        evidence_type = "case report"
        population = "a 54-year-old patient"
        sample_size = 1
        snippet = "The patient improved after treatment."
        curator = "clinician" if index % 2 == 0 else None
        extraction_method = "manual"

    source_record_id = f"nv3:{design}:{index}"
    return ClaimEvidence(
        id=_uuid("evidence", design, str(index)),
        claim_id=_uuid("claim", design, str(index)),
        snapshot_id=_uuid("snapshot", "nv3"),
        direction=EvidenceDirection.SUPPORTING,
        source_record_id=source_record_id,
        evidence_type=evidence_type,
        population=population,
        sample_size=sample_size,
        rationale=rationale,
        snippet=snippet,
        curator=curator,
        extraction_method=extraction_method,
        importer_version="nv3-benchmark-1",
        extracted_at=_FIXED_TIME,
        created_at=_FIXED_TIME,
        attributes={"benchmark_design": design, "benchmark_index": index},
    )


@dataclass(frozen=True)
class CalibrationCase:
    """One benchmark case: adjudicated truth and the heuristic's score."""

    case_id: str
    design: DesignLabel
    adjudicated: float
    score: float
    evidence: ClaimEvidence


def build_benchmark(*, cases_per_design: int = 40, seed: int = 0) -> list[CalibrationCase]:
    """Build the adjudicated benchmark deterministically.

    Default size is 200 cases (5 design classes x 40), matching the Rev5
    lighthouse specification.
    """
    rng = random.Random(seed)
    cases: list[CalibrationCase] = []
    for design in DESIGN_ORDER:
        for index in range(cases_per_design):
            evidence = _evidence(design, index, rng)
            quality = derive_evidence_quality(evidence)
            cases.append(
                CalibrationCase(
                    case_id=f"nv3:{design}:{index}",
                    design=design,
                    adjudicated=ADJUDICATED_SCORES[design],
                    score=heuristic_score(quality),
                    evidence=evidence,
                )
            )
    return cases


@dataclass(frozen=True)
class CalibrationMetrics:
    """Measured calibration of the heuristic on the benchmark."""

    cases: int
    overconfidence_fraction: float
    discrimination_auc: float
    mean_absolute_calibration_error: float
    false_high_rate: float
    positive_control: bool
    negative_control: bool
    per_design: dict[str, dict[str, float]]

    def as_observed(self) -> dict[str, float]:
        return {
            "overconfidence_fraction": self.overconfidence_fraction,
            "discrimination_auc": self.discrimination_auc,
            "mean_absolute_calibration_error": self.mean_absolute_calibration_error,
        }

    def as_dict(self) -> dict[str, object]:
        return {
            "cases": self.cases,
            **self.as_observed(),
            "false_high_rate": self.false_high_rate,
            "positive_control": self.positive_control,
            "negative_control": self.negative_control,
            "per_design": self.per_design,
            "score_protocol": SCORE_PROTOCOL,
        }


def calibration_metrics(cases: Sequence[CalibrationCase]) -> CalibrationMetrics:
    """Compute the contract metrics plus the charter-aligned diagnostics."""
    if not cases:
        raise ValueError("calibration needs at least one case")
    scores = {case.case_id: case.score for case in cases}
    positives = {case.case_id for case in cases if case.design in STRONG_DESIGNS}

    overconfidence = sum(1 for case in cases if case.score > case.adjudicated + 0.2) / len(cases)
    mae = sum(abs(case.score - case.adjudicated) for case in cases) / len(cases)

    weak = [case.score for case in cases if case.design in WEAK_DESIGNS]
    high_priority = [
        case.score for case in cases if case.design in {"regulatory_label", "phase3_rct"}
    ]
    false_high = sum(1 for score in weak if score >= 0.8) / len(weak) if weak else 0.0

    per_design: dict[str, dict[str, float]] = {}
    for design in DESIGN_ORDER:
        group = [case for case in cases if case.design == design]
        if group:
            per_design[design] = {
                "mean_score": round(sum(c.score for c in group) / len(group), 4),
                "adjudicated": ADJUDICATED_SCORES[design],
            }

    return CalibrationMetrics(
        cases=len(cases),
        overconfidence_fraction=round(overconfidence, 4),
        discrimination_auc=round(auc(scores, positives), 4),
        mean_absolute_calibration_error=round(mae, 4),
        false_high_rate=round(false_high, 4),
        positive_control=bool(
            high_priority
            and weak
            and (sum(high_priority) / len(high_priority)) > (sum(weak) / len(weak))
        ),
        negative_control=bool(weak and (sum(weak) / len(weak)) < 0.8),
        per_design=per_design,
    )
