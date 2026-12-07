"""Pydantic views for the disease-level phenotype evidence (Phenopacket-aligned) API.

The canonical artifact is the :class:`~med_research.biomed.phenopacket.models.PhenotypeEvidenceBundle`
produced by the pure export library. This envelope adds store-derived context
(counts, snapshots, export status) without altering the bundle's own honest
missingness fields.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from med_research.biomed.phenopacket.models import PhenotypeEvidenceBundle
from med_research.web.models.universal import ResearchDisclaimer

PhenopacketExportStatusLiteral = Literal["exported", "no_phenotype_claims"]


class PhenopacketBundleView(BaseModel):
    """One condition's phenotype evidence bundle plus its store-level context."""

    model_config = ConfigDict(frozen=True)

    condition_curie: str
    condition_label: str
    status: PhenopacketExportStatusLiteral = "exported"

    #: Number of ``HAS_PHENOTYPE`` claims found, including skipped ones.
    claim_count: int = 0
    evidence_count: int = 0
    supporting_evidence_count: int = 0
    contradictory_evidence_count: int = 0
    unique_phenotype_count: int = 0
    snapshot_ids: list[UUID] = Field(default_factory=list)
    #: Claims that could not be represented in the bundle (non-HPO object or no evidence).
    skipped_claim_count: int = 0

    bundle: PhenotypeEvidenceBundle
    disclaimer: ResearchDisclaimer = Field(default_factory=ResearchDisclaimer)


class PhenopacketCohortView(BaseModel):
    """Per-condition bundles for one requested cohort, in request order.

    ``condition_curies`` echoes the requested cohort and ``bundles[i]`` belongs
    to ``condition_curies[i]``. Totals are sums over every bundle in the cohort,
    so a condition with no phenotype claims contributes nothing rather than
    making the cohort look absent.
    """

    model_config = ConfigDict(frozen=True)

    condition_curies: list[str] = Field(default_factory=list)
    bundles: list[PhenopacketBundleView] = Field(default_factory=list)
    total_claim_count: int = 0
    total_evidence_count: int = 0
    conditions_without_phenotype_claims: list[str] = Field(default_factory=list)
    snapshot_ids: list[UUID] = Field(default_factory=list)
    disclaimer: ResearchDisclaimer = Field(default_factory=ResearchDisclaimer)
