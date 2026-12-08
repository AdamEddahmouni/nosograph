"""Fixture-backed tests for the Gene Ontology sync source.

No network, no live APIs: every case uses a small operator-supplied GO export
in a temporary directory and exercises the sync lifecycle directly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.biomed.models import Predicate
from med_research.biomed.sync import get_sync_source, list_sources
from med_research.biomed.sync.contracts import SyncSource
from med_research.biomed.sync.registry import SOURCE_MATRIX, list_syncable_sources
from med_research.biomed.sync.sources.go import GOSyncSource

pytestmark = pytest.mark.unit

FIXTURE = Path("tests/fixtures/biomed/go/minimal.json")


@pytest.fixture
def artifact(tmp_path: Path) -> Path:
    path = tmp_path / "go.json"
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_source_satisfies_sync_protocol(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    assert isinstance(source, SyncSource)
    assert source.source_id == "go"
    assert source.policy.resource_name == "go"
    assert source.policy.license_id == "CC-BY-4.0"
    assert source.policy.redistribution_policy == "permitted"


def test_discover_version_prefers_operator_pin(artifact: Path) -> None:
    (artifact.parent / "VERSION").write_text("releases/2026-02-01\n", encoding="utf-8")
    source = GOSyncSource(artifact_path=artifact)
    assert source.discover_version(staging_root=artifact.parent) == "releases/2026-02-01"


def test_discover_version_uses_in_artifact_release(artifact: Path) -> None:
    payload = json.loads(artifact.read_text(encoding="utf-8"))
    payload["release"] = "2026-01-15"
    artifact.write_text(json.dumps(payload), encoding="utf-8")
    source = GOSyncSource(artifact_path=artifact)
    assert source.discover_version(staging_root=artifact.parent) == "2026-01-15"


def test_discover_version_reads_obo_data_version(tmp_path: Path) -> None:
    obo = tmp_path / "go.obo"
    obo.write_text("format-version: 1.2\ndata-version: releases/2026-01-01\n", "utf-8")
    source = GOSyncSource(artifact_path=obo)
    assert source.discover_version(staging_root=tmp_path) == "releases/2026-01-01"


def test_discover_version_falls_back_to_mtime(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    version = source.discover_version(staging_root=artifact.parent)
    assert version == f"mtime-{artifact.stat().st_mtime_ns}"


def test_discover_version_without_artifact_names_expected_path(tmp_path: Path) -> None:
    source = GOSyncSource(artifact_path=tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError, match="GO artifact not found"):
        source.discover_version(staging_root=tmp_path)


def test_dry_run_fetch_copies_nothing(artifact: Path, tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    source = GOSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="v1", dry_run=True)
    assert root == artifact.parent
    assert not (staging / "v1").exists()


def test_publish_fetch_stages_artifact_and_pin(artifact: Path, tmp_path: Path) -> None:
    (artifact.parent / "VERSION").write_text("v1\n", encoding="utf-8")
    staging = tmp_path / "staging"
    source = GOSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="v1", dry_run=False)
    assert (root / "v1" / "go.json").is_file()
    pin = root / "v1" / "VERSION"
    assert pin.read_text(encoding="utf-8").strip() == "v1"


def test_missing_artifact_raises_file_not_found(tmp_path: Path) -> None:
    source = GOSyncSource(artifact_path=tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError, match="GO artifact not found"):
        source.fetch(staging_root=tmp_path / "staging", version="v1", dry_run=False)


def test_verify_returns_checksums(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    checksums = source.verify(artifact.parent)
    assert checksums["go.json"].startswith("sha256:")


def test_verify_rejects_empty_root(tmp_path: Path) -> None:
    source = GOSyncSource(artifact_path=tmp_path / "absent.json")
    with pytest.raises(ValueError, match="No GO artifact"):
        source.verify(tmp_path)


def test_normalize_delegates_to_adapter(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")

    assert bundle.snapshot.resource_name == "go"
    assert bundle.snapshot.version == "v1"
    curies = {entity.primary_curie for entity in bundle.entities}
    assert {"GO:0006954", "GO:0002376"} <= curies
    predicates = {claim.predicate for claim in bundle.claims}
    assert Predicate.IS_A in predicates
    assert Predicate.INVOLVES_PATHWAY in predicates


def test_normalize_is_deterministic(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    first = source.normalize(artifact.parent, version="v1")
    second = source.normalize(artifact.parent, version="v1")
    assert first.snapshot.checksum == second.snapshot.checksum
    assert [claim.id for claim in first.claims] == [claim.id for claim in second.claims]


def test_provenance_records_source_identity(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    provenance = source.build_provenance(
        bundle, stages_completed=["discover_version", "verify", "normalize"]
    )
    assert provenance.source_id == "go"
    assert provenance.resource_name == "go"
    assert provenance.importer_name == "GOSyncSource"
    assert provenance.checksum == bundle.snapshot.checksum
    assert provenance.manifest_fingerprint


def test_diff_detects_checksum_change(artifact: Path) -> None:
    source = GOSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")

    unchanged = source.diff(
        bundle, previous_checksum=bundle.snapshot.checksum, previous_counts=None
    )
    assert unchanged.changed is False

    changed = source.diff(bundle, previous_checksum="sha256:older", previous_counts={"claims": 0})
    assert changed.changed is True
    assert changed.counts_delta["claims"] == bundle.counts.claims


def test_sync_registration_includes_go() -> None:
    assert "go" in list_syncable_sources()
    assert "go" in list_sources()
    assert get_sync_source("go").source_id == "go"

    row = next(entry for entry in SOURCE_MATRIX if entry.source == "go")
    assert "GOSyncSource" in row.adapter
    assert row.tests == "tests/biomed/sync/test_go_sync.py"


def test_sync_service_dry_run_completes(repository, tmp_path: Path) -> None:
    from med_research.biomed.sync.lifecycle import SyncService
    from med_research.biomed.sync.models import SyncStage

    service = SyncService(repository, staging_root=tmp_path / "staging")
    report = service.run("go", dry_run=True, publish=False)

    assert report.succeeded, report.error
    stages = [item.stage for item in report.stages]
    assert SyncStage.DISCOVER_VERSION in stages
    assert SyncStage.VERIFY in stages
    assert SyncStage.NORMALIZE in stages
    assert SyncStage.DIFF in stages
    assert report.provenance is not None
    assert report.provenance.source_id == "go"
