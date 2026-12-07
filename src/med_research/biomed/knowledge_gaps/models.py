"""Domain models for the NosoGraph knowledge-gap engine.

Every gap is a descriptive record, never a single opaque quality score: it
names the category, the claim(s) and evidence it was derived from, the metrics
that triggered it, and an actionable next step. Identical inputs always produce
identical gap ids and ordering.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

KNOWLEDGE_GAP_SCHEMA_VERSION = "1.0"
KNOWLEDGE_GAP_ALGORITHM_ID = "nosograph-knowledge-gaps"
KNOWLEDGE_GAP_ALGORITHM_VERSION = "1.0.0"

GapCategoryLiteral = Literal[
    "MISSING_EVIDENCE",
    "WEAK_REPLICATION",
    "ANIMAL_TO_HUMAN_GAP",
    "MECHANISM_TO_TREATMENT_GAP",
    "BIOMARKER_VALIDATION_GAP",
    "CONTRADICTORY_EVIDENCE",
    "UNDERSPECIFIED_POPULATION",
    "MISSING_TEMPORAL_LINK",
]
GapSeverityLiteral = Literal["high", "medium", "low"]
GapStatusLiteral = Literal["analyzed", "no_claims"]

#: Canonical category order used for counts and deterministic sorting.
GAP_CATEGORIES: tuple[GapCategoryLiteral, ...] = (
    "MISSING_EVIDENCE",
    "CONTRADICTORY_EVIDENCE",
    "ANIMAL_TO_HUMAN_GAP",
    "BIOMARKER_VALIDATION_GAP",
    "WEAK_REPLICATION",
    "MECHANISM_TO_TREATMENT_GAP",
    "UNDERSPECIFIED_POPULATION",
    "MISSING_TEMPORAL_LINK",
)

#: Severity order, most urgent first.
GAP_SEVERITIES: tuple[GapSeverityLiteral, ...] = ("high", "medium", "low")


class GapMetrics(BaseModel):
    """Counts that triggered (or contextualize) one gap.

    ``independent_source_count`` is the number of distinct
    ``source_record_id`` values. NosoGraph does not model study identity, so a
    source record is the finest independence proxy the store offers; the field
    is named for that limitation rather than claiming true replication.
    """

    model_config = ConfigDict(frozen=True)

    claim_count: int = 0
    evidence_count: int = 0
    supporting_count: int = 0
    contradictory_count: int = 0
    independent_source_count: int = 0
    snapshot_count: int = 0
    human_evidence_count: int = 0
    non_human_evidence_count: int = 0
    population_recorded_count: int = 0
    dated_evidence_count: int = 0
    curated_evidence_count: int = 0


class KnowledgeGap(BaseModel):
    """One reproducible finding about a missing or weak part of the evidence base."""

    model_config = ConfigDict(frozen=True)

    gap_id: UUID
    category: GapCategoryLiteral
    severity: GapSeverityLiteral
    condition_curie: str
    claim_ids: list[UUID] = Field(default_factory=list)
    evidence_ids: list[UUID] = Field(default_factory=list)
    subject_curie: str = ""
    predicate: str = ""
    object_curie: str = ""
    title: str
    detail: str
    suggested_action: str
    metrics: GapMetrics = Field(default_factory=GapMetrics)


class KnowledgeGapCoverage(BaseModel):
    """What the analysis actually looked at, so an empty report is honest."""

    model_config = ConfigDict(frozen=True)

    claim_count: int = 0
    superseded_claim_count: int = 0
    evidence_count: int = 0
    snapshot_ids: list[UUID] = Field(default_factory=list)
    source_names: list[str] = Field(default_factory=list)


class KnowledgeGapReport(BaseModel):
    """Gap analysis for one condition."""

    model_config = ConfigDict(frozen=True)

    condition_curie: str
    condition_label: str = ""
    status: GapStatusLiteral = "analyzed"
    total_gaps: int = 0
    gaps: list[KnowledgeGap] = Field(default_factory=list)
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_severity: dict[str, int] = Field(default_factory=dict)
    coverage: KnowledgeGapCoverage = Field(default_factory=KnowledgeGapCoverage)
    snapshot_ids: list[UUID] = Field(default_factory=list)
    schema_version: str = KNOWLEDGE_GAP_SCHEMA_VERSION
    algorithm_id: str = KNOWLEDGE_GAP_ALGORITHM_ID
    algorithm_version: str = KNOWLEDGE_GAP_ALGORITHM_VERSION


class KnowledgeGapCohortReport(BaseModel):
    """Gap analysis for 1-5 conditions plus cross-condition category presence."""

    model_config = ConfigDict(frozen=True)

    condition_curies: list[str] = Field(default_factory=list)
    reports: list[KnowledgeGapReport] = Field(default_factory=list)
    shared_categories: list[str] = Field(default_factory=list)
    category_presence: dict[str, list[str]] = Field(default_factory=dict)
    schema_version: str = KNOWLEDGE_GAP_SCHEMA_VERSION
    algorithm_id: str = KNOWLEDGE_GAP_ALGORITHM_ID
    algorithm_version: str = KNOWLEDGE_GAP_ALGORITHM_VERSION
