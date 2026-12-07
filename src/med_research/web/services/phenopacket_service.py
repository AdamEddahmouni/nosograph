"""Derive the experimental phenotype evidence bundle from the canonical store.

The pure builder in :mod:`med_research.biomed.phenopacket` never reads the
database: this service gathers a condition's ``HAS_PHENOTYPE`` claims, their
evidence, and each evidence snapshot's provenance, then hands that payload to
the builder. Store facts that cannot be represented in the bundle (a non-HPO
phenotype object, a claim without evidence) are never dropped silently: they are
counted and reported as bundle warnings.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from med_research.biomed.models import (
    ClaimEvidence,
    EvidenceDirection,
    Predicate,
)
from med_research.biomed.phenopacket import build_bundle
from med_research.biomed.phenopacket.models import (
    EvidenceSourceInput,
    PhenotypeEvidenceBundle,
    PhenotypeEvidenceBundleInput,
    PhenotypeEvidenceInput,
)
from med_research.biomed.repository import BiomedicalRepository, ClaimView
from med_research.web.models.phenopacket import (
    PhenopacketBundleView,
    PhenopacketCohortView,
    PhenopacketExportStatusLiteral,
)
from med_research.web.models.universal import ResearchDisclaimer

_HPO_ID_PATTERN = re.compile(r"^HP:\d{7}$")
_VALID_HPO_ID = _HPO_ID_PATTERN.fullmatch

#: Source id used when evidence points at a snapshot the store no longer holds.
UNKNOWN_SOURCE_ID = "biomed_store"

#: Claim qualifiers rendered verbatim into the annotation notes, in this order.
_NOTE_QUALIFIERS = ("onset", "sex", "modifier")

_DISCLAIMER = ResearchDisclaimer()

ExportStatus = PhenopacketExportStatusLiteral


@dataclass(frozen=True)
class ConditionPhenotypeExport:
    """One condition's derived bundle plus the store counts that explain it."""

    condition_curie: str
    condition_label: str
    status: ExportStatus
    bundle: PhenotypeEvidenceBundle
    claim_count: int
    evidence_count: int
    supporting_evidence_count: int
    contradictory_evidence_count: int
    unique_phenotype_count: int
    snapshot_ids: list[UUID]
    skipped_claim_count: int


def _entity_label(repository: BiomedicalRepository, curie: str) -> str | None:
    """Return the stored label for ``curie``, or None when the store has no label.

    None is deliberately distinct from an empty string: the bundle renders it as
    ``NOT_RECORDED`` instead of inventing a label.
    """

    view = repository.get_entity(curie)
    if view is None or view.revision is None:
        return None
    label = (view.revision.label or "").strip()
    return label or None


def _frequency(qualifiers: dict[str, Any]) -> str | None:
    """Carry the claim's frequency qualifier verbatim; never synthesize one."""

    value = qualifiers.get("frequency")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _notes(claim_view: ClaimView, evidence: list[ClaimEvidence]) -> str | None:
    """Render qualifier context and evidence rationales as deterministic free text."""

    parts: list[str] = []
    for key in _NOTE_QUALIFIERS:
        value = claim_view.claim.qualifiers.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            parts.append(f"{key}: {text}")
    parts.extend(
        sorted(
            {
                item.rationale.strip()
                for item in evidence
                if item.rationale and item.rationale.strip()
            }
        )
    )
    return "; ".join(parts) or None


def _source(repository: BiomedicalRepository, evidence: ClaimEvidence) -> EvidenceSourceInput:
    snapshot = repository.get_snapshot(evidence.snapshot_id)
    return EvidenceSourceInput(
        source_id=snapshot.resource_name if snapshot is not None else UNKNOWN_SOURCE_ID,
        source_record_id=evidence.source_record_id,
        source_url=evidence.source_url or (snapshot.source_url if snapshot is not None else None),
        version=snapshot.version if snapshot is not None else "",
        checksum=snapshot.checksum if snapshot is not None else "",
        attribution=snapshot.attribution if snapshot is not None else "",
    )


def _phenotype_inputs(
    repository: BiomedicalRepository, claim_view: ClaimView
) -> list[PhenotypeEvidenceInput]:
    """Group one claim's evidence by direction into bundle annotations."""

    hpo_id = claim_view.object_curie
    hpo_label = _entity_label(repository, hpo_id)
    frequency = _frequency(claim_view.claim.qualifiers)

    by_direction: dict[EvidenceDirection, list[ClaimEvidence]] = {}
    for evidence in claim_view.evidence:
        by_direction.setdefault(evidence.direction, []).append(evidence)

    inputs: list[PhenotypeEvidenceInput] = []
    for direction in sorted(by_direction, key=lambda item: item.value):
        evidence = by_direction[direction]
        sources = sorted(
            {_source(repository, item) for item in evidence},
            key=lambda ref: (
                ref.source_id,
                ref.source_record_id,
                ref.version,
                ref.checksum,
            ),
        )
        inputs.append(
            PhenotypeEvidenceInput(
                hpo_id=hpo_id,
                hpo_label=hpo_label,
                direction=direction,
                frequency=frequency,
                notes=_notes(claim_view, evidence),
                sources=sources,
            )
        )
    return inputs


def export_condition(repository: BiomedicalRepository, curie: str) -> ConditionPhenotypeExport:
    """Build the deterministic phenotype evidence bundle for one condition.

    The caller is responsible for checking that ``curie`` names an existing
    condition; a missing entity simply yields ``NOT_RECORDED`` labels here.
    """

    label = _entity_label(repository, curie)
    claims = repository.list_claims(curie, predicate=Predicate.HAS_PHENOTYPE)

    phenotypes: list[PhenotypeEvidenceInput] = []
    snapshot_ids: set[UUID] = set()
    hpo_terms: set[str] = set()
    evidence_count = 0
    supporting = 0
    contradictory = 0
    skipped_non_hpo = 0
    skipped_without_evidence = 0
    skipped_not_current = 0

    for claim_view in claims:
        if _VALID_HPO_ID(claim_view.object_curie) is None:
            skipped_non_hpo += 1
            continue
        if not claim_view.evidence:
            skipped_without_evidence += 1
            continue
        if not repository.claim_is_current(claim_view.claim.id):
            skipped_not_current += 1
            continue
        evidence_count += len(claim_view.evidence)
        supporting += sum(
            1 for item in claim_view.evidence if item.direction is EvidenceDirection.SUPPORTING
        )
        contradictory += sum(
            1 for item in claim_view.evidence if item.direction is EvidenceDirection.CONTRADICTORY
        )
        snapshot_ids.update(item.snapshot_id for item in claim_view.evidence)
        hpo_terms.add(claim_view.object_curie)
        phenotypes.extend(_phenotype_inputs(repository, claim_view))

    bundle = build_bundle(
        PhenotypeEvidenceBundleInput(
            disease_curie=curie,
            disease_label=label,
            phenotypes=phenotypes,
        )
    )

    extra_warnings: list[str] = []
    if skipped_non_hpo:
        extra_warnings.append(
            f"{skipped_non_hpo} HAS_PHENOTYPE claim(s) with a non-HPO object were skipped; "
            "only HPO phenotype terms are exported."
        )
    if skipped_without_evidence:
        extra_warnings.append(
            f"{skipped_without_evidence} HAS_PHENOTYPE claim(s) without an evidence record "
            "were skipped; no phenotype assertion is inferred from them."
        )
    if skipped_not_current:
        extra_warnings.append(
            f"{skipped_not_current} HAS_PHENOTYPE claim(s) were superseded or backed only by "
            "inactive snapshots and were skipped; the export reflects current claims."
        )
    if extra_warnings:
        bundle = bundle.model_copy(update={"warnings": [*bundle.warnings, *extra_warnings]})

    return ConditionPhenotypeExport(
        condition_curie=curie,
        condition_label=label or curie,
        status="exported" if claims else "no_phenotype_claims",
        bundle=bundle,
        claim_count=len(claims),
        evidence_count=evidence_count,
        supporting_evidence_count=supporting,
        contradictory_evidence_count=contradictory,
        unique_phenotype_count=len(hpo_terms),
        snapshot_ids=sorted(snapshot_ids),
        skipped_claim_count=skipped_non_hpo + skipped_without_evidence + skipped_not_current,
    )


def to_view(export: ConditionPhenotypeExport) -> PhenopacketBundleView:
    """Wrap a derived export in the API view, keeping the bundle untouched."""

    return PhenopacketBundleView(
        condition_curie=export.condition_curie,
        condition_label=export.condition_label,
        status=export.status,
        claim_count=export.claim_count,
        evidence_count=export.evidence_count,
        supporting_evidence_count=export.supporting_evidence_count,
        contradictory_evidence_count=export.contradictory_evidence_count,
        unique_phenotype_count=export.unique_phenotype_count,
        snapshot_ids=export.snapshot_ids,
        skipped_claim_count=export.skipped_claim_count,
        bundle=export.bundle,
        disclaimer=_DISCLAIMER,
    )


def export_cohort(
    repository: BiomedicalRepository, curies: Sequence[str]
) -> list[ConditionPhenotypeExport]:
    """Export every condition in ``curies``, preserving request order."""

    return [export_condition(repository, curie) for curie in curies]


def to_cohort_view(exports: Sequence[ConditionPhenotypeExport]) -> PhenopacketCohortView:
    """Aggregate per-condition exports without hiding empty conditions."""

    bundles = [to_view(export) for export in exports]
    return PhenopacketCohortView(
        condition_curies=[export.condition_curie for export in exports],
        bundles=bundles,
        total_claim_count=sum(export.claim_count for export in exports),
        total_evidence_count=sum(export.evidence_count for export in exports),
        conditions_without_phenotype_claims=[
            export.condition_curie for export in exports if export.status == "no_phenotype_claims"
        ],
        snapshot_ids=sorted({snapshot for export in exports for snapshot in export.snapshot_ids}),
        disclaimer=_DISCLAIMER,
    )
