"""View helpers for the knowledge-gap API."""

from __future__ import annotations

from collections.abc import Sequence

from med_research.biomed.knowledge_gaps.models import (
    GapCategoryLiteral,
    GapSeverityLiteral,
    KnowledgeGap,
    KnowledgeGapCohortReport,
    KnowledgeGapReport,
)
from med_research.web.models.knowledge_gaps import (
    GapMetricsView,
    KnowledgeGapCohortView,
    KnowledgeGapCoverageView,
    KnowledgeGapReportView,
    KnowledgeGapView,
)
from med_research.web.models.universal import ResearchDisclaimer

_DISCLAIMER = ResearchDisclaimer()


def to_gap_view(gap: KnowledgeGap) -> KnowledgeGapView:
    return KnowledgeGapView(
        gap_id=gap.gap_id,
        category=gap.category,
        severity=gap.severity,
        condition_curie=gap.condition_curie,
        claim_ids=gap.claim_ids,
        evidence_ids=gap.evidence_ids,
        subject_curie=gap.subject_curie,
        predicate=gap.predicate,
        object_curie=gap.object_curie,
        title=gap.title,
        detail=gap.detail,
        suggested_action=gap.suggested_action,
        metrics=GapMetricsView.model_validate(gap.metrics.model_dump()),
    )


def to_report_view(
    report: KnowledgeGapReport,
    *,
    categories: Sequence[GapCategoryLiteral] | None = None,
    severities: Sequence[GapSeverityLiteral] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> KnowledgeGapReportView:
    category_filter = set(categories or ())
    severity_filter = set(severities or ())
    filtered = [
        gap
        for gap in report.gaps
        if (not category_filter or gap.category in category_filter)
        and (not severity_filter or gap.severity in severity_filter)
    ]
    page = filtered[offset : offset + limit]
    return KnowledgeGapReportView(
        condition_curie=report.condition_curie,
        condition_label=report.condition_label,
        status=report.status,
        total_gaps=report.total_gaps,
        filtered_gaps=len(filtered),
        gaps=[to_gap_view(gap) for gap in page],
        counts_by_category=report.counts_by_category,
        counts_by_severity=report.counts_by_severity,
        coverage=KnowledgeGapCoverageView.model_validate(report.coverage.model_dump()),
        snapshot_ids=report.snapshot_ids,
        limit=limit,
        offset=offset,
        schema_version=report.schema_version,
        algorithm_id=report.algorithm_id,
        algorithm_version=report.algorithm_version,
        disclaimer=_DISCLAIMER,
    )


def to_cohort_view(
    cohort: KnowledgeGapCohortReport,
    *,
    limit_per_condition: int = 20,
) -> KnowledgeGapCohortView:
    return KnowledgeGapCohortView(
        condition_curies=cohort.condition_curies,
        reports=[to_report_view(report, limit=limit_per_condition) for report in cohort.reports],
        shared_categories=cohort.shared_categories,
        category_presence=cohort.category_presence,
        schema_version=cohort.schema_version,
        algorithm_id=cohort.algorithm_id,
        algorithm_version=cohort.algorithm_version,
        disclaimer=_DISCLAIMER,
    )
