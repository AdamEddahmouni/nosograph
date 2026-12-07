"""Deterministic knowledge-gap derivation for one condition or a small cohort.

The engine only reads the canonical store. Each rule is explicit and
evidence-backed:

* ``MISSING_EVIDENCE`` - an assertion has no evidence record at all.
* ``CONTRADICTORY_EVIDENCE`` - supporting and contradictory records coexist.
* ``ANIMAL_TO_HUMAN_GAP`` - only animal / in-vitro / computational records.
* ``BIOMARKER_VALIDATION_GAP`` - a biomarker assertion without human evidence.
* ``WEAK_REPLICATION`` - a single independent source record.
* ``MECHANISM_TO_TREATMENT_GAP`` - pathway assertions but no treatment assertion.
* ``UNDERSPECIFIED_POPULATION`` - evidence records without a population.
* ``MISSING_TEMPORAL_LINK`` - evidence records without a publication date.

Gap records are descriptive checklists, not a score: a claim may appear in
several categories when several independent problems apply. Metadata gaps are
aggregated per condition so a large store does not produce one record per row.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID, uuid5

from med_research.biomed.errors import BiomedicalValidationError
from med_research.biomed.evidence_quality import derive_evidence_quality
from med_research.biomed.identifiers import BIOMED_NAMESPACE, normalize_curie
from med_research.biomed.knowledge_gaps.models import (
    GAP_CATEGORIES,
    GAP_SEVERITIES,
    GapCategoryLiteral,
    GapMetrics,
    GapSeverityLiteral,
    KnowledgeGap,
    KnowledgeGapCohortReport,
    KnowledgeGapCoverage,
    KnowledgeGapReport,
)
from med_research.biomed.models import Claim, ClaimEvidence, EvidenceDirection, Predicate
from med_research.biomed.repository import BiomedicalRepository, ClaimView

_MAX_COHORT_SIZE = 5
_HUMAN = "human"
_NON_HUMAN = frozenset({"animal", "in_vitro", "computational"})
_SEVERITY_RANK = {severity: index for index, severity in enumerate(GAP_SEVERITIES)}
_CATEGORY_RANK = {category: index for index, category in enumerate(GAP_CATEGORIES)}
_METADATA_CATEGORIES: tuple[GapCategoryLiteral, ...] = (
    "UNDERSPECIFIED_POPULATION",
    "MISSING_TEMPORAL_LINK",
)


def knowledge_gap_uuid(
    condition_curie: str,
    category: GapCategoryLiteral,
    *,
    claim_id: UUID | None = None,
    discriminator: str = "",
) -> UUID:
    """Deterministic UUID for a gap so repeated runs are byte-identical."""
    subject = str(claim_id) if claim_id is not None else "aggregate"
    return uuid5(
        BIOMED_NAMESPACE,
        f"knowledge_gap|{condition_curie}|{category}|{subject}|{discriminator}",
    )


def _metrics(evidence: Sequence[ClaimEvidence], *, claim_count: int) -> GapMetrics:
    supporting = sum(1 for item in evidence if item.direction is EvidenceDirection.SUPPORTING)
    qualities = [derive_evidence_quality(item) for item in evidence]
    return GapMetrics(
        claim_count=claim_count,
        evidence_count=len(evidence),
        supporting_count=supporting,
        contradictory_count=len(evidence) - supporting,
        independent_source_count=len({item.source_record_id for item in evidence}),
        snapshot_count=len({item.snapshot_id for item in evidence}),
        human_evidence_count=sum(1 for item in qualities if item.species_context == _HUMAN),
        non_human_evidence_count=sum(1 for item in qualities if item.species_context in _NON_HUMAN),
        population_recorded_count=sum(
            1 for item in evidence if item.population and item.population.strip()
        ),
        dated_evidence_count=sum(
            1 for item in evidence if item.publication_date and item.publication_date.strip()
        ),
        curated_evidence_count=sum(1 for item in evidence if item.curator),
    )


def _gap(
    condition_curie: str,
    category: GapCategoryLiteral,
    severity: GapSeverityLiteral,
    *,
    title: str,
    detail: str,
    suggested_action: str,
    metrics: GapMetrics,
    claim: Claim | None = None,
    claim_ids: Sequence[UUID] = (),
    evidence: Sequence[ClaimEvidence] = (),
    discriminator: str = "",
) -> KnowledgeGap:
    ids = list(claim_ids) if claim_ids else ([claim.id] if claim is not None else [])
    return KnowledgeGap(
        gap_id=knowledge_gap_uuid(
            condition_curie,
            category,
            claim_id=claim.id if claim is not None else None,
            discriminator=discriminator,
        ),
        category=category,
        severity=severity,
        condition_curie=condition_curie,
        claim_ids=sorted(ids, key=str),
        evidence_ids=sorted((item.id for item in evidence), key=str),
        subject_curie=claim.subject_curie if claim is not None else condition_curie,
        predicate=claim.predicate.value if claim is not None else "",
        object_curie=claim.object_curie if claim is not None else "",
        title=title,
        detail=detail,
        suggested_action=suggested_action,
        metrics=metrics,
    )


def _sort_key(gap: KnowledgeGap) -> tuple[object, ...]:
    return (
        _SEVERITY_RANK[gap.severity],
        _CATEGORY_RANK[gap.category],
        gap.subject_curie,
        gap.predicate,
        gap.object_curie,
        str(gap.gap_id),
    )


class KnowledgeGapEngine:
    """Derive deterministic knowledge gaps from the canonical biomedical store."""

    def __init__(self, repository: BiomedicalRepository) -> None:
        self.repository = repository

    def analyze_condition(self, condition_curie: str) -> KnowledgeGapReport:
        """Analyze every non-superseded assertion whose subject is ``condition_curie``."""
        normalized = normalize_curie(condition_curie)
        claim_views = self.repository.list_claims(normalized)
        gaps: list[KnowledgeGap] = []
        analyzed: list[ClaimView] = []
        superseded = 0
        for view in claim_views:
            if self.repository.claim_is_superseded(view.claim.id):
                superseded += 1
                continue
            analyzed.append(view)
            gaps.extend(self._claim_gaps(normalized, view))

        gaps.extend(self._mechanism_to_treatment_gap(normalized, analyzed))
        gaps.extend(self._metadata_gaps(normalized, analyzed))
        gaps.sort(key=_sort_key)

        evidence = [item for view in analyzed for item in view.evidence]
        snapshot_ids = sorted({item.snapshot_id for item in evidence}, key=str)
        return KnowledgeGapReport(
            condition_curie=normalized,
            condition_label=self._condition_label(normalized),
            status="analyzed" if analyzed else "no_claims",
            total_gaps=len(gaps),
            gaps=gaps,
            counts_by_category=self._counts([gap.category for gap in gaps], GAP_CATEGORIES),
            counts_by_severity=self._counts([gap.severity for gap in gaps], GAP_SEVERITIES),
            coverage=KnowledgeGapCoverage(
                claim_count=len(analyzed),
                superseded_claim_count=superseded,
                evidence_count=len(evidence),
                snapshot_ids=snapshot_ids,
                source_names=self._source_names(snapshot_ids),
            ),
            snapshot_ids=snapshot_ids,
        )

    def analyze_cohort(self, condition_curies: Sequence[str]) -> KnowledgeGapCohortReport:
        """Analyze 1-5 conditions and report which gap categories they share."""
        normalized: list[str] = []
        for curie in condition_curies:
            value = normalize_curie(curie)
            if value not in normalized:
                normalized.append(value)
        if not normalized:
            raise BiomedicalValidationError("at least one condition CURIE is required")
        if len(normalized) > _MAX_COHORT_SIZE:
            raise BiomedicalValidationError(
                f"a knowledge-gap cohort supports at most {_MAX_COHORT_SIZE} conditions"
            )

        reports = [self.analyze_condition(curie) for curie in normalized]
        presence: dict[str, list[str]] = {}
        for report in reports:
            for category in sorted({gap.category for gap in report.gaps}):
                presence.setdefault(category, []).append(report.condition_curie)
        shared = sorted(
            category for category, conditions in presence.items() if len(conditions) == len(reports)
        )
        ordered_presence = {category: sorted(presence[category]) for category in sorted(presence)}
        return KnowledgeGapCohortReport(
            condition_curies=normalized,
            reports=reports,
            shared_categories=shared,
            category_presence=ordered_presence,
        )

    # -- per-claim rules -------------------------------------------------

    def _claim_gaps(self, condition_curie: str, view: ClaimView) -> list[KnowledgeGap]:
        claim = view.claim
        evidence = view.evidence
        if not evidence:
            return [
                _gap(
                    condition_curie,
                    "MISSING_EVIDENCE",
                    "high",
                    claim=claim,
                    metrics=GapMetrics(claim_count=1),
                    title="Claim has no evidence",
                    detail=(
                        f"{claim.predicate.value} {claim.subject_curie} -> "
                        f"{claim.object_curie} is asserted with no evidence record attached."
                    ),
                    suggested_action=(
                        "Attach at least one evidence record with provenance, or retract the claim."
                    ),
                )
            ]

        metrics = _metrics(evidence, claim_count=1)
        gaps: list[KnowledgeGap] = []

        if metrics.supporting_count and metrics.contradictory_count:
            severity: GapSeverityLiteral = (
                "high" if metrics.contradictory_count >= metrics.supporting_count else "medium"
            )
            gaps.append(
                _gap(
                    condition_curie,
                    "CONTRADICTORY_EVIDENCE",
                    severity,
                    claim=claim,
                    evidence=evidence,
                    metrics=metrics,
                    title="Supporting and contradictory evidence coexist",
                    detail=(
                        f"{metrics.supporting_count} supporting and "
                        f"{metrics.contradictory_count} contradictory record(s) disagree on "
                        f"{claim.predicate.value} {claim.subject_curie} -> {claim.object_curie}."
                    ),
                    suggested_action=(
                        "Review the conflicting records, compare population and method, and "
                        "record why they disagree instead of dropping one side."
                    ),
                )
            )

        if metrics.human_evidence_count == 0:
            if claim.predicate is Predicate.HAS_BIOMARKER:
                gaps.append(
                    _gap(
                        condition_curie,
                        "BIOMARKER_VALIDATION_GAP",
                        "high",
                        claim=claim,
                        evidence=evidence,
                        metrics=metrics,
                        title="Biomarker lacks human validation",
                        detail=(
                            f"Biomarker {claim.object_curie} is asserted for "
                            f"{claim.subject_curie} with no human evidence record "
                            f"({metrics.non_human_evidence_count} non-human record(s))."
                        ),
                        suggested_action=(
                            "Add human validation evidence for this biomarker, or label the "
                            "assertion as preclinical."
                        ),
                    )
                )
            elif metrics.non_human_evidence_count:
                severity = "high" if claim.predicate is Predicate.TREATED_BY else "medium"
                gaps.append(
                    _gap(
                        condition_curie,
                        "ANIMAL_TO_HUMAN_GAP",
                        severity,
                        claim=claim,
                        evidence=evidence,
                        metrics=metrics,
                        title="Only non-human evidence recorded",
                        detail=(
                            f"{metrics.non_human_evidence_count} animal, in-vitro, or "
                            f"computational record(s) and no human record support "
                            f"{claim.predicate.value} {claim.subject_curie} -> "
                            f"{claim.object_curie}."
                        ),
                        suggested_action=(
                            "Look for human evidence and keep the assertion labeled preclinical "
                            "until it exists."
                        ),
                    )
                )

        if metrics.independent_source_count <= 1 and not metrics.contradictory_count:
            gaps.append(
                _gap(
                    condition_curie,
                    "WEAK_REPLICATION",
                    "medium",
                    claim=claim,
                    evidence=evidence,
                    metrics=metrics,
                    title="Single independent source",
                    detail=(
                        f"{claim.predicate.value} {claim.subject_curie} -> "
                        f"{claim.object_curie} rests on "
                        f"{metrics.independent_source_count} independent source record(s) "
                        f"across {metrics.snapshot_count} snapshot(s)."
                    ),
                    suggested_action=(
                        "Seek an independent source or study before treating this assertion "
                        "as replicated."
                    ),
                )
            )
        return gaps

    # -- aggregate rules -------------------------------------------------

    def _mechanism_to_treatment_gap(
        self, condition_curie: str, views: Sequence[ClaimView]
    ) -> list[KnowledgeGap]:
        mechanism = [view for view in views if view.claim.predicate is Predicate.INVOLVES_PATHWAY]
        treatment = [view for view in views if view.claim.predicate is Predicate.TREATED_BY]
        if not mechanism or treatment:
            return []
        evidence = [item for view in mechanism for item in view.evidence]
        metrics = _metrics(evidence, claim_count=len(mechanism))
        return [
            _gap(
                condition_curie,
                "MECHANISM_TO_TREATMENT_GAP",
                "medium",
                claim_ids=[view.claim.id for view in mechanism],
                evidence=evidence,
                metrics=metrics,
                title="Mechanism without treatment evidence",
                detail=(
                    f"{len(mechanism)} pathway assertion(s) are recorded but no treatment "
                    "assertion exists; the mechanism-to-treatment link is unstudied."
                ),
                suggested_action=(
                    "Add treatment evidence for the condition, or mark the therapeutic "
                    "implication as unstudied rather than inferred."
                ),
            )
        ]

    def _metadata_gaps(
        self, condition_curie: str, views: Sequence[ClaimView]
    ) -> list[KnowledgeGap]:
        with_evidence = [view for view in views if view.evidence]
        gaps: list[KnowledgeGap] = []
        for category in _METADATA_CATEGORIES:
            affected: list[ClaimView] = []
            for view in with_evidence:
                metrics = _metrics(view.evidence, claim_count=1)
                if category == "UNDERSPECIFIED_POPULATION":
                    missing = metrics.population_recorded_count == 0
                else:
                    missing = metrics.dated_evidence_count == 0
                if missing:
                    affected.append(view)
            if not affected:
                continue
            evidence = [item for view in affected for item in view.evidence]
            metrics = _metrics(evidence, claim_count=len(affected))
            if category == "UNDERSPECIFIED_POPULATION":
                title = "Study population not recorded"
                detail = (
                    f"{len(affected)} claim(s) carry evidence with no study population; "
                    f"{metrics.evidence_count} record(s) affected."
                )
                action = (
                    "Record the study population on the evidence row so species and cohort "
                    "context can be evaluated."
                )
            else:
                title = "Publication date not recorded"
                detail = (
                    f"{len(affected)} claim(s) carry evidence with no publication date; "
                    f"{metrics.evidence_count} record(s) affected."
                )
                action = (
                    "Record the publication date to enable temporal analysis and recency "
                    "assessment."
                )
            gaps.append(
                _gap(
                    condition_curie,
                    category,
                    "low",
                    claim_ids=[view.claim.id for view in affected],
                    evidence=evidence,
                    metrics=metrics,
                    title=title,
                    detail=detail,
                    suggested_action=action,
                )
            )
        return gaps

    # -- helpers ---------------------------------------------------------

    def _condition_label(self, curie: str) -> str:
        view = self.repository.get_entity(curie)
        if view is None or view.revision is None:
            return ""
        return view.revision.label or ""

    def _source_names(self, snapshot_ids: Sequence[UUID]) -> list[str]:
        names: set[str] = set()
        for snapshot_id in snapshot_ids:
            snapshot = self.repository.get_snapshot(snapshot_id)
            if snapshot is not None and snapshot.resource_name:
                names.add(snapshot.resource_name)
        return sorted(names)

    @staticmethod
    def _counts(values: Sequence[str], keys: Sequence[str]) -> dict[str, int]:
        counts = {key: 0 for key in keys}
        for value in values:
            if value in counts:
                counts[value] += 1
        return counts


__all__ = ["KnowledgeGapEngine", "knowledge_gap_uuid"]
