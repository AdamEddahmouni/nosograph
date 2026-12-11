"""Unit tests for phenotype-anchor coverage of curated modules (#200)."""

from __future__ import annotations

import pytest

from med_research.biomed.phenotype_anchor import (
    HPOA_ABSENCE_REGISTRY,
    PhenotypeAnchorStatus,
    check_phenotype_anchors,
    module_mondo_ids,
    stale_absence_entries,
    unclassified_absences,
)
from med_research.diseases.identifiers import CI_VALIDATED_DISEASES

pytestmark = pytest.mark.unit


class _Repo:
    """Minimal repository stub: count claims per subject."""

    def __init__(self, counts: dict[str, int]) -> None:
        self.counts = counts

    def list_claims(self, subject_curie: str, *, predicate=None):
        return [object()] * self.counts.get(subject_curie, 0)


def _status(disease_id: str, claims: int, registered: bool) -> PhenotypeAnchorStatus:
    return PhenotypeAnchorStatus(
        disease_id=disease_id,
        mondo_id="MONDO:0000001",
        phenotype_claims=claims,
        registered_absent=registered,
    )


def test_module_mondo_ids_covers_every_curated_disease():
    mapping = module_mondo_ids()
    assert set(mapping) == set(CI_VALIDATED_DISEASES)
    assert all(value.startswith("MONDO:") for value in mapping.values())


def test_absence_registry_is_consistent_with_the_registry():
    mapping = module_mondo_ids()
    assert set(HPOA_ABSENCE_REGISTRY) <= set(mapping)
    for disease_id, entry in HPOA_ABSENCE_REGISTRY.items():
        assert entry["mondo_id"] == mapping[disease_id]
        assert entry["reason"]


def test_check_phenotype_anchors_reads_counts():
    mapping = module_mondo_ids()
    anchored_mondo = mapping["sle"]
    statuses = check_phenotype_anchors(_Repo({anchored_mondo: 3}))
    by_id = {status.disease_id: status for status in statuses}
    assert by_id["sle"].anchored
    assert by_id["sle"].phenotype_claims == 3


def test_unclassified_absences_flags_unregistered_gaps():
    statuses = [_status("x", 0, registered=False), _status("y", 0, registered=True)]
    assert unclassified_absences(statuses) == ["x"]


def test_stale_absence_entries_flags_now_anchored_modules():
    statuses = [_status("x", 2, registered=True), _status("y", 0, registered=True)]
    assert stale_absence_entries(statuses) == ["x"]
