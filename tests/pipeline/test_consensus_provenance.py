"""Unit tests for L3 consensus provenance (#196)."""

from __future__ import annotations

import pytest

from med_research.diseases.curation_tiers import CURATION_TIER_DEFINITIONS
from med_research.pipeline.gene_expression.geo import (
    CURATED_CONSENSUS_DISEASES,
    CURATED_CONSENSUS_PROVENANCE,
    DISEASE_CONSENSUS_GENES,
    build_consensus_signature,
    consensus_provenance,
)

pytestmark = pytest.mark.unit


def test_every_consensus_member_has_a_provenance_entry():
    assert set(DISEASE_CONSENSUS_GENES) == set(CURATED_CONSENSUS_DISEASES)
    assert set(CURATED_CONSENSUS_PROVENANCE) == set(DISEASE_CONSENSUS_GENES)


def test_provenance_entries_are_explicit():
    for disease, entry in CURATED_CONSENSUS_PROVENANCE.items():
        status = entry["status"]
        assert status in {"derived", "not_derivable"}, disease
        if status == "not_derivable":
            assert entry["reason"], disease
            assert entry["sources_searched"], disease
        else:
            assert entry["study_accessions"], disease


def test_unregistered_member_is_flagged_not_guessed():
    entry = consensus_provenance("not-a-member")
    assert entry["status"] == "unregistered"
    assert entry["study_accessions"] == []


def test_signature_reports_unreproducible_provenance():
    result = build_consensus_signature([{"accession": "GSE1000"}], disease="sle")
    provenance = result["provenance"]
    assert provenance["provenance_status"] == "not_derivable"
    assert provenance["consensus_derived_from_studies"] is False
    assert provenance["reproducible_from_repository"] is False
    assert provenance["study_accessions"] == []
    assert provenance["study_accessions_recorded"] is False
    assert result["requested_study_accessions"] == ["GSE1000"]


def test_gene_entries_carry_the_member_provenance():
    result = build_consensus_signature([{"accession": "GSE1000"}], disease="sle")
    entry = next(iter(result["upregulated"].values()))
    assert entry["provenance_status"] == "not_derivable"
    assert entry["study_accessions"] == []


def test_tier_definition_has_no_hardcoded_member_count():
    text = CURATION_TIER_DEFINITIONS["L3"]
    assert "23 ids" not in text
    assert "not recorded" not in text.lower()
