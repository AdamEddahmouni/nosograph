"""Fixture-backed tests for the GWAS Catalog import adapter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.biomed.imports.gwas_catalog_adapter import GwasCatalogImportAdapter
from med_research.biomed.models import EvidenceDirection, Predicate, ResourcePolicy

pytestmark = pytest.mark.unit

FIXTURE = Path("tests/fixtures/biomed/gwas_catalog/minimal.tsv")


def _policy() -> ResourcePolicy:
    return ResourcePolicy(
        resource_name="gwas_catalog",
        license_id="EMBL-EBI-ToU",
        license_url="https://www.ebi.ac.uk/about/terms-of-use",
        redistribution_policy="user_supplied",
    )


def test_parse_tsv_builds_deduplicated_claims() -> None:
    bundle = GwasCatalogImportAdapter().parse(FIXTURE, _policy(), version="v1")

    assert bundle.snapshot.resource_name == "gwas_catalog"
    assert bundle.snapshot.version == "v1"
    pairs = {(claim.subject_curie, claim.object_curie) for claim in bundle.claims}
    assert ("MONDO:0007915", "HGNC:STAT4") in pairs
    assert ("MONDO:0007915", "HGNC:IRF5") in pairs
    # Row 2 keeps the EFO CURIE when no Mondo join is supplied.
    assert ("EFO:0000685", "HGNC:PTPN22") in pairs
    assert len(bundle.claims) == len(pairs), "claims must be unique per (disease, gene)"
    assert all(claim.predicate is Predicate.ASSOCIATED_WITH_GENE for claim in bundle.claims)
    assert all(evidence.direction is EvidenceDirection.SUPPORTING for evidence in bundle.evidence)


def test_parse_reports_skipped_and_unresolved_rows() -> None:
    bundle = GwasCatalogImportAdapter().parse(FIXTURE, _policy(), version="v1")
    codes = {warning.code for warning in bundle.warnings}
    assert {"skipped_row", "invalid_trait_curie", "unmapped_trait_curie"} <= codes


def test_mondo_mapping_joins_efo_trait() -> None:
    bundle = GwasCatalogImportAdapter().parse(
        FIXTURE, _policy(), version="v1", mondo_mappings={"EFO:0000685": "MONDO:0008383"}
    )
    subjects = {claim.subject_curie for claim in bundle.claims}
    assert "MONDO:0008383" in subjects
    assert "EFO:0000685" not in subjects
    assert not any(
        warning.code == "unmapped_trait_curie" and warning.source_record_id == "EFO:0000685"
        for warning in bundle.warnings
    )


def test_each_association_row_becomes_evidence() -> None:
    bundle = GwasCatalogImportAdapter().parse(FIXTURE, _policy(), version="v1")
    # Rows 1, 2 and 3 (two genes) are usable; the rest are skipped.
    assert len(bundle.evidence) == 4
    assert {evidence.strength_label for evidence in bundle.evidence} >= {"1e-10", "3e-8"}
    assert all(evidence.source_record_id for evidence in bundle.evidence)


def test_parse_is_deterministic() -> None:
    adapter = GwasCatalogImportAdapter()
    first = adapter.parse(FIXTURE, _policy(), version="v1")
    second = adapter.parse(FIXTURE, _policy(), version="v1")
    assert first.snapshot.checksum == second.snapshot.checksum
    assert [claim.id for claim in first.claims] == [claim.id for claim in second.claims]
    assert [item.id for item in first.evidence] == [item.id for item in second.evidence]


def test_parse_json_records(tmp_path: Path) -> None:
    payload = {
        "release_date": "2026-11-20",
        "associations": [
            {
                "mapped_trait_uri": "http://purl.obolibrary.org/obo/MONDO_0007915",
                "mapped_gene": "STAT4",
                "study_accession": "GCST9",
                "snp": "1",
                "p_value": "1e-9",
            },
            {
                "mapped_trait_uri": "MONDO:0005147",
                "mapped_gene": "INS",
                "study_accession": "GCST10",
                "snp": "2",
                "p_value": "4e-12",
            },
        ],
    }
    path = tmp_path / "gwas.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    bundle = GwasCatalogImportAdapter().parse(path, _policy(), version="v2")
    assert bundle.snapshot.artifact_format == "json"
    assert {(c.subject_curie, c.object_curie) for c in bundle.claims} == {
        ("MONDO:0007915", "HGNC:STAT4"),
        ("MONDO:0005147", "HGNC:INS"),
    }
