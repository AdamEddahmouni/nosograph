"""Fixture-backed tests for the GWAS Catalog sync source.

No network, no live APIs: every case builds a small operator-supplied export in
a temporary directory and exercises the sync lifecycle directly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.biomed.models import EvidenceDirection, Predicate
from med_research.biomed.sync import get_sync_source, list_sources
from med_research.biomed.sync.contracts import SyncSource
from med_research.biomed.sync.registry import SOURCE_MATRIX, list_syncable_sources
from med_research.biomed.sync.sources.gwas_catalog import GwasCatalogSyncSource

pytestmark = pytest.mark.unit

HEADER = (
    "STUDY ACCESSION\tDISEASE/TRAIT\tMAPPED_TRAIT\tMAPPED_TRAIT_URI\t"
    "REPORTED GENE(S)\tMAPPED_GENE\tSNP_ID_CURRENT\tP-VALUE\tPUBMED ID\n"
)
ROWS = [
    "GCST000001\tSystemic lupus erythematosus\tSystemic lupus erythematosus\t"
    "http://purl.obolibrary.org/obo/MONDO_0007915\tSTAT4\tSTAT4\t12345\t1e-10\t111",
    "GCST000002\tRheumatoid arthritis\tRheumatoid arthritis\t"
    "http://www.ebi.ac.uk/efo/EFO_0000685\tPTPN22\tPTPN22\t23456\t3e-8\t222",
]


@pytest.fixture
def artifact(tmp_path: Path) -> Path:
    path = tmp_path / "gwas_catalog.tsv"
    path.write_text(HEADER + "\n".join(ROWS) + "\n", encoding="utf-8")
    return path


def test_source_satisfies_sync_protocol(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    assert isinstance(source, SyncSource)
    assert source.source_id == "gwas_catalog"
    assert source.policy.resource_name == "gwas_catalog"
    assert source.policy.redistribution_policy == "user_supplied"


def test_discover_version_prefers_operator_pin(artifact: Path) -> None:
    (artifact.parent / "VERSION").write_text("2026-11-20\n", encoding="utf-8")
    source = GwasCatalogSyncSource(artifact_path=artifact)
    assert source.discover_version(staging_root=artifact.parent) == "2026-11-20"


def test_discover_version_uses_in_artifact_release(tmp_path: Path) -> None:
    path = tmp_path / "gwas.json"
    path.write_text(json.dumps({"release_date": "2026-10-05", "associations": []}), "utf-8")
    source = GwasCatalogSyncSource(artifact_path=path)
    assert source.discover_version(staging_root=tmp_path) == "2026-10-05"


def test_discover_version_falls_back_to_mtime(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    version = source.discover_version(staging_root=artifact.parent)
    assert version == f"mtime-{artifact.stat().st_mtime_ns}"


def test_discover_version_without_artifact_names_expected_path(tmp_path: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=tmp_path / "missing.tsv")
    with pytest.raises(FileNotFoundError, match="GWAS Catalog artifact not found"):
        source.discover_version(staging_root=tmp_path)


def test_dry_run_fetch_copies_nothing(artifact: Path, tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    source = GwasCatalogSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="v1", dry_run=True)
    assert root == artifact.parent
    assert not (staging / "v1").exists()


def test_publish_fetch_stages_artifact_and_pin(artifact: Path, tmp_path: Path) -> None:
    (artifact.parent / "VERSION").write_text("2026-11-20\n", encoding="utf-8")
    staging = tmp_path / "staging"
    source = GwasCatalogSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="2026-11-20", dry_run=False)
    assert (root / "2026-11-20" / "gwas_catalog.tsv").is_file()
    pin = root / "2026-11-20" / "VERSION"
    assert pin.read_text(encoding="utf-8").strip() == "2026-11-20"


def test_missing_artifact_raises_file_not_found(tmp_path: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=tmp_path / "absent.tsv")
    with pytest.raises(FileNotFoundError, match="GWAS Catalog artifact not found"):
        source.fetch(staging_root=tmp_path / "staging", version="v1", dry_run=False)


def test_verify_returns_checksums(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    checksums = source.verify(artifact.parent)
    assert checksums["gwas_catalog.tsv"].startswith("sha256:")


def test_verify_rejects_empty_root(tmp_path: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=tmp_path / "absent.tsv")
    with pytest.raises(ValueError, match="No GWAS Catalog artifact"):
        source.verify(tmp_path)


def test_normalize_delegates_to_adapter(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    assert bundle.snapshot.version == "v1"
    assert {claim.predicate for claim in bundle.claims} == {Predicate.ASSOCIATED_WITH_GENE}
    assert {evidence.direction for evidence in bundle.evidence} == {EvidenceDirection.SUPPORTING}


def test_normalize_is_deterministic(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    first = source.normalize(artifact.parent, version="v1")
    second = source.normalize(artifact.parent, version="v1")
    assert first.snapshot.checksum == second.snapshot.checksum
    assert [claim.id for claim in first.claims] == [claim.id for claim in second.claims]


def test_provenance_records_source_identity(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    provenance = source.build_provenance(
        bundle, stages_completed=["discover_version", "verify", "normalize"]
    )
    assert provenance.source_id == "gwas_catalog"
    assert provenance.resource_name == "gwas_catalog"
    assert provenance.importer_name == "GwasCatalogSyncSource"
    assert provenance.checksum == bundle.snapshot.checksum
    assert provenance.manifest_fingerprint


def test_diff_detects_checksum_change(artifact: Path) -> None:
    source = GwasCatalogSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")

    unchanged = source.diff(
        bundle, previous_checksum=bundle.snapshot.checksum, previous_counts=None
    )
    assert unchanged.changed is False

    changed = source.diff(bundle, previous_checksum="sha256:older", previous_counts={"claims": 0})
    assert changed.changed is True
    assert changed.counts_delta["claims"] == bundle.counts.claims


def test_sync_registration_includes_gwas_catalog() -> None:
    assert "gwas_catalog" in list_syncable_sources()
    assert "gwas_catalog" in list_sources()
    assert get_sync_source("gwas_catalog").source_id == "gwas_catalog"

    row = next(entry for entry in SOURCE_MATRIX if entry.source == "gwas_catalog")
    assert "GwasCatalogSyncSource" in row.adapter
    assert row.tests == "tests/biomed/sync/test_gwas_catalog_sync.py"


def test_sync_service_dry_run_completes(repository, tmp_path: Path) -> None:
    from med_research.biomed.sync.lifecycle import SyncService
    from med_research.biomed.sync.models import SyncStage

    service = SyncService(repository, staging_root=tmp_path / "staging")
    report = service.run("gwas_catalog", dry_run=True, publish=False)

    assert report.succeeded, report.error
    stages = [item.stage for item in report.stages]
    assert SyncStage.DISCOVER_VERSION in stages
    assert SyncStage.VERIFY in stages
    assert SyncStage.NORMALIZE in stages
    assert SyncStage.DIFF in stages
    assert report.provenance is not None
    assert report.provenance.source_id == "gwas_catalog"
