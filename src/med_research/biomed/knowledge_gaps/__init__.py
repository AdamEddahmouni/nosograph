"""Deterministic knowledge-gap analysis over the canonical biomedical store.

A *knowledge gap* is a structured statement about what the evidence base does
not support yet, not an opaque quality score. The engine reads claims and
evidence that are already persisted, applies explicit rules, and returns
reproducible records with the metrics that triggered each rule.

Status: EXPERIMENTAL. See :mod:`med_research.biomed.knowledge_gaps.engine`.
"""

from med_research.biomed.knowledge_gaps.engine import KnowledgeGapEngine
from med_research.biomed.knowledge_gaps.models import (
    GAP_CATEGORIES,
    GAP_SEVERITIES,
    KNOWLEDGE_GAP_ALGORITHM_ID,
    KNOWLEDGE_GAP_ALGORITHM_VERSION,
    KNOWLEDGE_GAP_SCHEMA_VERSION,
    GapCategoryLiteral,
    GapMetrics,
    GapSeverityLiteral,
    GapStatusLiteral,
    KnowledgeGap,
    KnowledgeGapCohortReport,
    KnowledgeGapCoverage,
    KnowledgeGapReport,
)

__all__ = [
    "GAP_CATEGORIES",
    "GAP_SEVERITIES",
    "KNOWLEDGE_GAP_ALGORITHM_ID",
    "KNOWLEDGE_GAP_ALGORITHM_VERSION",
    "KNOWLEDGE_GAP_SCHEMA_VERSION",
    "GapCategoryLiteral",
    "GapMetrics",
    "GapSeverityLiteral",
    "GapStatusLiteral",
    "KnowledgeGap",
    "KnowledgeGapCohortReport",
    "KnowledgeGapCoverage",
    "KnowledgeGapEngine",
    "KnowledgeGapReport",
]
