"""Unit tests for the deterministic knowledge-gap engine."""

from __future__ import annotations

from typing import Any

import pytest

from med_research.biomed.errors import BiomedicalValidationError
from med_research.biomed.identifiers import (
    claim_evidence_uuid,
    claim_uuid,
    entity_revision_uuid,
    entity_uuid,
    snapshot_uuid,
)
from med_research.biomed.knowledge_gaps import (
    GAP_CATEGORIES,
    KnowledgeGapEngine,
    KnowledgeGapReport,
)
from med_research.biomed.models import (
    Claim,
    ClaimEvidence,
    Entity,
    EntityRevision,
    EntityType,
    EvidenceDirection,
    Predicate,
    ResourceSnapshot,
)
from med_research.biomed.repository import BiomedicalRepository

CONDITION = "MONDO:0007915"
OTHER_CONDITION = "MONDO:0008390"


def _snapshot(
    repository: BiomedicalRepository,
    *,
    resource_name: str = "test-source",
    version: str = "1.0",
    checksum: str = "sha256:test",
) -> ResourceSnapshot:
    snapshot = ResourceSnapshot(
        id=snapshot_uuid(resource_name, version, checksum),
        resource_name=resource_name,
        version=version,
        checksum=checksum,
    )
    repository.upsert_snapshot(snapshot)
    repository.activate_snapshot(resource_name, snapshot.id)
    return snapshot


def _condition_entity(
    repository: BiomedicalRepository,
    snapshot: ResourceSnapshot,
    *,
    curie: str = CONDITION,
    label: str = "systemic lupus erythematosus",
) -> Entity:
    entity = Entity(
        id=entity_uuid(EntityType.CONDITION, curie),
        primary_curie=curie,
        entity_type=EntityType.CONDITION,
        created_in_snapshot_id=snapshot.id,
    )
    repository.upsert_entity(entity)
    repository.add_entity_revision(
        EntityRevision(
            id=entity_revision_uuid(entity.id, snapshot.id),
            entity_id=entity.id,
            snapshot_id=snapshot.id,
            label=label,
        )
    )
    return entity


def _claim(
    repository: BiomedicalRepository,
    snapshot: ResourceSnapshot,
    *,
    subject: str = CONDITION,
    predicate: Predicate = Predicate.HAS_PHENOTYPE,
    object_curie: str = "HP:0001945",
    qualifiers: dict[str, Any] | None = None,
    supersedes: Claim | None = None,
    evidence: tuple[tuple[EvidenceDirection, str, dict[str, Any]], ...] = (),
) -> Claim:
    claim = Claim(
        id=claim_uuid(subject, predicate, object_curie, qualifiers),
        subject_curie=subject,
        object_curie=object_curie,
        predicate=predicate,
        qualifiers=qualifiers or {},
        supersedes_claim_id=supersedes.id if supersedes is not None else None,
    )
    repository.add_claim(claim)
    for direction, source_record_id, fields in evidence:
        repository.add_claim_evidence(
            ClaimEvidence(
                id=claim_evidence_uuid(claim.id, snapshot.id, direction, source_record_id),
                claim_id=claim.id,
                snapshot_id=snapshot.id,
                direction=direction,
                source_record_id=source_record_id,
                **fields,
            )
        )
    return claim


def _gaps(report: KnowledgeGapReport, category: str) -> list[Any]:
    return [gap for gap in report.gaps if gap.category == category]


def _one(report: KnowledgeGapReport, category: str) -> Any:
    matches = _gaps(report, category)
    assert len(matches) == 1, f"expected exactly one {category} gap, got {len(matches)}"
    return matches[0]


def test_missing_evidence_is_high_severity(repository: BiomedicalRepository) -> None:
    snapshot = _snapshot(repository)
    claim = _claim(repository, snapshot)

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    gap = _one(report, "MISSING_EVIDENCE")
    assert gap.severity == "high"
    assert gap.claim_ids == [claim.id]
    assert gap.metrics.evidence_count == 0
    assert gap.predicate == "HAS_PHENOTYPE"


def test_contradictory_evidence_is_reported_with_counts(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=(
            (EvidenceDirection.SUPPORTING, "record-1", {"population": "human cohort"}),
            (EvidenceDirection.CONTRADICTORY, "record-2", {"population": "human cohort"}),
        ),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    gap = _one(report, "CONTRADICTORY_EVIDENCE")
    assert gap.severity == "high"
    assert gap.metrics.supporting_count == 1
    assert gap.metrics.contradictory_count == 1


def test_single_source_is_weak_replication(repository: BiomedicalRepository) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"population": "human"}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    gap = _one(report, "WEAK_REPLICATION")
    assert gap.severity == "medium"
    assert gap.metrics.independent_source_count == 1


def test_two_independent_sources_are_not_weak_replication(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=(
            (EvidenceDirection.SUPPORTING, "record-1", {"population": "human"}),
            (EvidenceDirection.SUPPORTING, "record-2", {"population": "human"}),
        ),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    assert _gaps(report, "WEAK_REPLICATION") == []


def test_animal_only_evidence_is_animal_to_human_gap(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"rationale": "mouse model study"}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    gap = _one(report, "ANIMAL_TO_HUMAN_GAP")
    assert gap.severity == "medium"
    assert gap.metrics.human_evidence_count == 0
    assert gap.metrics.non_human_evidence_count == 1


def test_human_evidence_closes_animal_to_human_gap(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"population": "human cohort"}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    assert _gaps(report, "ANIMAL_TO_HUMAN_GAP") == []


def test_biomarker_without_human_evidence_is_validation_gap(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        predicate=Predicate.HAS_BIOMARKER,
        object_curie="CHEBI:15377",
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"rationale": "mouse model study"}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    gap = _one(report, "BIOMARKER_VALIDATION_GAP")
    assert gap.severity == "high"
    # The more specific biomarker category replaces the generic species gap.
    assert _gaps(report, "ANIMAL_TO_HUMAN_GAP") == []


def test_mechanism_without_treatment_is_reported(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        predicate=Predicate.INVOLVES_PATHWAY,
        object_curie="GO:0006954",
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"population": "human"}),),
    )

    engine = KnowledgeGapEngine(repository)
    report = engine.analyze_condition(CONDITION)
    gap = _one(report, "MECHANISM_TO_TREATMENT_GAP")
    assert gap.severity == "medium"
    assert gap.metrics.claim_count == 1

    _claim(
        repository,
        snapshot,
        predicate=Predicate.TREATED_BY,
        object_curie="CHEBI:15377",
        evidence=((EvidenceDirection.SUPPORTING, "record-2", {"population": "human"}),),
    )
    assert _gaps(engine.analyze_condition(CONDITION), "MECHANISM_TO_TREATMENT_GAP") == []


def test_metadata_gaps_are_aggregated_per_condition(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=(
            (EvidenceDirection.SUPPORTING, "record-1", {}),
            (EvidenceDirection.SUPPORTING, "record-2", {}),
        ),
    )
    _claim(
        repository,
        snapshot,
        object_curie="HP:0001873",
        evidence=((EvidenceDirection.SUPPORTING, "record-3", {}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    population = _one(report, "UNDERSPECIFIED_POPULATION")
    assert population.severity == "low"
    assert population.metrics.claim_count == 2
    assert population.metrics.evidence_count == 3

    temporal = _one(report, "MISSING_TEMPORAL_LINK")
    assert temporal.severity == "low"
    assert temporal.metrics.claim_count == 2


def test_recorded_metadata_closes_metadata_gaps(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=(
            (
                EvidenceDirection.SUPPORTING,
                "record-1",
                {"population": "human cohort", "publication_date": "2020-01-01"},
            ),
        ),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    assert _gaps(report, "UNDERSPECIFIED_POPULATION") == []
    assert _gaps(report, "MISSING_TEMPORAL_LINK") == []


def test_superseded_claim_is_excluded_and_counted(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    old = _claim(repository, snapshot, object_curie="HP:0000001")
    _claim(
        repository,
        snapshot,
        object_curie="HP:0000002",
        supersedes=old,
        evidence=((EvidenceDirection.SUPPORTING, "record-1", {"population": "human"}),),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    assert report.coverage.superseded_claim_count == 1
    assert report.coverage.claim_count == 1
    assert _gaps(report, "MISSING_EVIDENCE") == []


def test_analysis_is_deterministic(repository: BiomedicalRepository) -> None:
    snapshot = _snapshot(repository)
    _condition_entity(repository, snapshot)
    _claim(
        repository,
        snapshot,
        evidence=(
            (EvidenceDirection.SUPPORTING, "record-1", {"rationale": "mouse model"}),
            (EvidenceDirection.CONTRADICTORY, "record-2", {}),
        ),
    )

    engine = KnowledgeGapEngine(repository)
    first = engine.analyze_condition(CONDITION)
    second = engine.analyze_condition(CONDITION)

    assert first == second
    assert [gap.gap_id for gap in first.gaps] == [gap.gap_id for gap in second.gaps]
    assert first.condition_label == "systemic lupus erythematosus"


def test_unknown_condition_reports_no_claims(repository: BiomedicalRepository) -> None:
    report = KnowledgeGapEngine(repository).analyze_condition("MONDO:9999999")

    assert report.status == "no_claims"
    assert report.total_gaps == 0
    assert report.gaps == []
    assert set(report.counts_by_category) == set(GAP_CATEGORIES)
    assert all(count == 0 for count in report.counts_by_category.values())


def test_gaps_are_ordered_by_severity_then_category(
    repository: BiomedicalRepository,
) -> None:
    snapshot = _snapshot(repository)
    _claim(
        repository,
        snapshot,
        evidence=(
            (EvidenceDirection.SUPPORTING, "record-1", {}),
            (EvidenceDirection.CONTRADICTORY, "record-2", {}),
        ),
    )

    report = KnowledgeGapEngine(repository).analyze_condition(CONDITION)

    ranks = {"high": 0, "medium": 1, "low": 2}
    severities = [ranks[gap.severity] for gap in report.gaps]
    assert severities == sorted(severities)


def test_cohort_reports_shared_categories(repository: BiomedicalRepository) -> None:
    snapshot = _snapshot(repository)
    _claim(repository, snapshot, subject=CONDITION)
    _claim(repository, snapshot, subject=OTHER_CONDITION, object_curie="HP:0000002")

    cohort = KnowledgeGapEngine(repository).analyze_cohort([CONDITION, OTHER_CONDITION])

    assert cohort.condition_curies == [CONDITION, OTHER_CONDITION]
    assert len(cohort.reports) == 2
    assert "MISSING_EVIDENCE" in cohort.shared_categories
    assert cohort.category_presence["MISSING_EVIDENCE"] == [CONDITION, OTHER_CONDITION]


def test_cohort_deduplicates_and_validates_size(repository: BiomedicalRepository) -> None:
    engine = KnowledgeGapEngine(repository)
    assert engine.analyze_cohort([CONDITION, CONDITION]).condition_curies == [CONDITION]

    curies = [f"MONDO:100000{i}" for i in range(6)]
    with pytest.raises(BiomedicalValidationError):
        engine.analyze_cohort(curies)
    with pytest.raises(BiomedicalValidationError):
        engine.analyze_cohort([])
