"""Pydantic views for the knowledge-gap API."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from med_research.biomed.knowledge_gaps.models import (
    GapCategoryLiteral,
    GapSeverityLiteral,
    GapStatusLiteral,
)
from med_research.web.models.universal import ResearchDisclaimer


class GapMetricsView(BaseModel):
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


class KnowledgeGapView(BaseModel):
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
    metrics: GapMetricsView = Field(default_factory=GapMetricsView)


class KnowledgeGapCoverageView(BaseModel):
    model_config = ConfigDict(frozen=True)

    claim_count: int = 0
    superseded_claim_count: int = 0
    evidence_count: int = 0
    snapshot_ids: list[UUID] = Field(default_factory=list)
    source_names: list[str] = Field(default_factory=list)


class KnowledgeGapReportView(BaseModel):
    """Filtered, paginated knowledge-gap report for one condition.

    ``counts_by_*`` and ``total_gaps`` always describe the unfiltered report;
    ``filtered_gaps`` is the number of gaps matching the query filters and
    ``gaps`` is the requested page of those matches.
    """

    model_config = ConfigDict(frozen=True)

    condition_curie: str
    condition_label: str = ""
    status: GapStatusLiteral = "analyzed"
    total_gaps: int = 0
    filtered_gaps: int = 0
    gaps: list[KnowledgeGapView] = Field(default_factory=list)
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_severity: dict[str, int] = Field(default_factory=dict)
    coverage: KnowledgeGapCoverageView = Field(default_factory=KnowledgeGapCoverageView)
    snapshot_ids: list[UUID] = Field(default_factory=list)
    limit: int = 50
    offset: int = 0
    schema_version: str
    algorithm_id: str
    algorithm_version: str
    disclaimer: ResearchDisclaimer = Field(default_factory=ResearchDisclaimer)


class KnowledgeGapCohortView(BaseModel):
    """Per-condition reports plus which gap categories the whole cohort shares."""

    model_config = ConfigDict(frozen=True)

    condition_curies: list[str] = Field(default_factory=list)
    reports: list[KnowledgeGapReportView] = Field(default_factory=list)
    shared_categories: list[str] = Field(default_factory=list)
    category_presence: dict[str, list[str]] = Field(default_factory=dict)
    schema_version: str
    algorithm_id: str
    algorithm_version: str
    disclaimer: ResearchDisclaimer = Field(default_factory=ResearchDisclaimer)
