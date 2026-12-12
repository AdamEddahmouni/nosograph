"""Phenotype-anchor coverage for curated disease modules (issue #200).

The phenotype differential-diagnosis experiment found that several curated
modules have no HPOA annotation under their MONDO id, so the module-level
claim could not be judged. This module makes that coverage explicit: every
curated module is either anchored (HPOA phenotype claims exist in the store)
or recorded in :data:`HPOA_ABSENCE_REGISTRY` with the query that established
the absence, so a module can never silently drift out of both sets.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable

from med_research.biomed.models import Predicate
from med_research.diseases.identifiers import CI_VALIDATED_DISEASES
from med_research.diseases.scaffold import load_disease_registry

if TYPE_CHECKING:
    from med_research.biomed.repository import BiomedicalRepository

__all__ = [
    "HPOA_ABSENCE_REGISTRY",
    "HPOA_QUERY",
    "PhenotypeAnchorStatus",
    "check_phenotype_anchors",
    "module_mondo_ids",
    "stale_absence_entries",
    "unclassified_absences",
]

#: The query used for the recorded absences (run against data/biomedical.sqlite3).
HPOA_QUERY = (
    "select count(*) from claims where predicate = 'HAS_PHENOTYPE' and subject_curie = '{mondo_id}'"
)

#: Curated modules with no HPOA phenotype claims under their MONDO id in the
#: imported HPOA snapshot at implementation time. Re-check with
#: ``scripts/check_phenotype_anchors.py`` before treating an entry as permanent.
HPOA_ABSENCE_REGISTRY: dict[str, dict[str, str]] = {
    "ad": {
        "mondo_id": "MONDO:0004975",
        "reason": "no HAS_PHENOTYPE claim in the imported HPOA snapshot",
    },
    "ibd": {
        "mondo_id": "MONDO:0005265",
        "reason": "no HAS_PHENOTYPE claim in the imported HPOA snapshot",
    },
    "ms": {
        "mondo_id": "MONDO:0005301",
        "reason": "no HAS_PHENOTYPE claim in the imported HPOA snapshot",
    },
    "ssc": {
        "mondo_id": "MONDO:0005100",
        "reason": "no HAS_PHENOTYPE claim in the imported HPOA snapshot",
    },
}


def _normalize(value: object) -> str:
    return str(value or "").strip().upper().replace("_", ":")


def module_mondo_ids(disease_ids: Iterable[str] | None = None) -> dict[str, str]:
    """Map each curated module slug to its MONDO id from the disease registry."""
    wanted = set(disease_ids) if disease_ids is not None else set(CI_VALIDATED_DISEASES)
    mapping: dict[str, str] = {}
    for entry in load_disease_registry():
        slug = str(entry.get("id") or "")
        if slug not in wanted:
            continue
        for field in ("mondo_id", "efo_id"):
            value = _normalize(entry.get(field))
            if value.startswith("MONDO:"):
                mapping[slug] = value
                break
    return mapping


@dataclass(frozen=True)
class PhenotypeAnchorStatus:
    """One module's phenotype anchor state."""

    disease_id: str
    mondo_id: str
    phenotype_claims: int
    registered_absent: bool

    @property
    def anchored(self) -> bool:
        return self.phenotype_claims > 0

    def to_dict(self) -> dict[str, object]:
        return {
            "disease_id": self.disease_id,
            "mondo_id": self.mondo_id,
            "phenotype_claims": self.phenotype_claims,
            "anchored": self.anchored,
            "registered_absent": self.registered_absent,
        }


def check_phenotype_anchors(
    repository: BiomedicalRepository, disease_ids: Iterable[str] | None = None
) -> list[PhenotypeAnchorStatus]:
    """Query the store for each curated module's HPOA phenotype claims."""
    statuses: list[PhenotypeAnchorStatus] = []
    for disease_id, mondo_id in sorted(module_mondo_ids(disease_ids).items()):
        claims = repository.list_claims(mondo_id, predicate=Predicate.HAS_PHENOTYPE)
        statuses.append(
            PhenotypeAnchorStatus(
                disease_id=disease_id,
                mondo_id=mondo_id,
                phenotype_claims=len(claims),
                registered_absent=disease_id in HPOA_ABSENCE_REGISTRY,
            )
        )
    return statuses


def unclassified_absences(statuses: Iterable[PhenotypeAnchorStatus]) -> list[str]:
    """Modules with no phenotype claims that are not in the absence registry."""
    return [
        status.disease_id
        for status in statuses
        if not status.anchored and not status.registered_absent
    ]


def stale_absence_entries(statuses: Iterable[PhenotypeAnchorStatus]) -> list[str]:
    """Absence-registry entries that now do have phenotype claims."""
    return [
        status.disease_id for status in statuses if status.anchored and status.registered_absent
    ]
