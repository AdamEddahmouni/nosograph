"""Disease-level phenotype evidence export (Phenopacket-aligned) API.

These routes derive the experimental bundle from the canonical biomedical store.
The bundle describes disease-level evidence only: it is not a patient
Phenopacket and contains no observations of an individual.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from med_research.biomed.identifiers import normalize_curie
from med_research.biomed.models import EntityType
from med_research.biomed.phenopacket import dumps_bundle
from med_research.biomed.repository import BiomedicalRepository
from med_research.biomed.store_readiness import require_schema_initialized
from med_research.web.dependencies_biomed import BiomedicalRepositoryDep
from med_research.web.models.phenopacket import PhenopacketBundleView, PhenopacketCohortView
from med_research.web.services import phenopacket_service

router = APIRouter(prefix="/api/v1", tags=["Universal Biomedical"])

MAX_COHORT_SIZE = 5


def _require_condition(repository: BiomedicalRepository, curie: str) -> str:
    """Validate the store, the CURIE, and that it names a condition; return the CURIE."""

    require_schema_initialized(repository)
    try:
        normalized = normalize_curie(curie)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    entity = repository.get_entity(normalized)
    if entity is None:
        raise HTTPException(status_code=404, detail=f"Condition '{curie}' not found")
    if entity.entity.entity_type is not EntityType.CONDITION:
        raise HTTPException(
            status_code=422,
            detail=f"Entity '{normalized}' is not a condition",
        )
    return normalized


@router.get(
    "/conditions/{curie}/phenopacket",
    response_model=PhenopacketBundleView,
    summary="Disease-level phenotype evidence bundle",
)
def get_condition_phenopacket(
    curie: str,
    repository: BiomedicalRepositoryDep,
) -> PhenopacketBundleView:
    """Return the Phenopacket-aligned evidence bundle for one condition.

    Missing values are encoded as ``NOT_RECORDED`` and listed in
    ``bundle.missing_fields``; an empty phenotype list never means "known
    absent".
    """

    normalized = _require_condition(repository, curie)
    return phenopacket_service.to_view(phenopacket_service.export_condition(repository, normalized))


@router.get(
    "/nosograph/phenopackets",
    response_model=PhenopacketCohortView,
    summary="Phenotype evidence bundles for a condition cohort",
)
def get_phenopacket_cohort(
    repository: BiomedicalRepositoryDep,
    condition_curie: Annotated[list[str], Query()],
) -> PhenopacketCohortView:
    """Return one bundle per requested condition, in request order.

    Each bundle keeps its own explicit missingness; the cohort totals never
    stand in for a condition that has no phenotype claims (see
    ``conditions_without_phenotype_claims``).
    """

    require_schema_initialized(repository)
    if len(condition_curie) > MAX_COHORT_SIZE:
        raise HTTPException(
            status_code=422,
            detail=f"At most {MAX_COHORT_SIZE} conditions can be exported per cohort request",
        )
    normalized = [_require_condition(repository, curie) for curie in condition_curie]
    return phenopacket_service.to_cohort_view(
        phenopacket_service.export_cohort(repository, normalized)
    )


@router.get(
    "/conditions/{curie}/phenopacket/export",
    summary="Download the canonical phenotype evidence bundle",
    response_class=Response,
)
def export_condition_phenopacket(
    curie: str,
    repository: BiomedicalRepositoryDep,
) -> Response:
    """Download the bundle as canonical JSON (sorted keys, compact, LF, trailing newline).

    Identical store contents produce byte-identical output: no timestamp or
    random id is embedded in the artifact.
    """

    normalized = _require_condition(repository, curie)
    export = phenopacket_service.export_condition(repository, normalized)
    filename = f"nosograph-phenopacket-{normalized.replace(':', '_')}.json"
    return Response(
        content=dumps_bundle(export.bundle),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
