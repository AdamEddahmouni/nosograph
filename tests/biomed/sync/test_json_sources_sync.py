"""Fixture-backed tests for the OpenFDA, ChEMBL and PubChem sync sources.

No network and no live APIs: each case stages a small operator-supplied JSON
artifact in a temporary directory and exercises the lifecycle directly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.biomed.sync import get_sync_source, list_sources
from med_research.biomed.sync.contracts import SyncSource
from med_research.biomed.sync.registry import SOURCE_MATRIX
from med_research.biomed.sync.sources.chembl import ChEMBLSyncSource
from med_research.biomed.sync.sources.openfda import OpenFDASyncSource
from med_research.biomed.sync.sources.pubchem import PubChemSyncSource

pytestmark = pytest.mark.unit

CASES = [
    (OpenFDASyncSource, "openfda", "tests/fixtures/biomed/openfda/minimal.json", "2026-01-15"),
    (ChEMBLSyncSource, "chembl", "tests/fixtures/biomed/chembl/minimal.json", "35"),
    (PubChemSyncSource, "pubchem", "tests/fixtures/biomed/pubchem/minimal.json", "2026.03"),
]
IDS = ["openfda", "chembl", "pubchem"]


def _versioned_payload(source_cls: type, raw: object) -> object:
    """Wrap a fixture payload so the upstream release is recorded in the artifact."""
    if source_cls is OpenFDASyncSource:
        return {"meta": {"last_updated": "2026-01-15", "version": "v2"}, "results": raw["results"]}
    if source_cls is ChEMBLSyncSource:
        return {"chembl_release": "35", "activities": raw}
    return {"Release": "2026.03", "bioactivities": raw}


@pytest.fixture(params=CASES, ids=IDS)
def case(request, tmp_path: Path):
    source_cls, source_id, fixture_path, expected_version = request.param
    raw = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    artifact = tmp_path / f"{source_id}.json"
    artifact.write_text(json.dumps(_versioned_payload(source_cls, raw)), encoding="utf-8")
    return source_cls, source_id, artifact, expected_version


def test_source_satisfies_sync_protocol(case):
    source_cls, source_id, artifact, _ = case
    source = source_cls(artifact_path=artifact)
    assert isinstance(source, SyncSource)
    assert source.source_id == source_id
    assert source.policy.resource_name == source_id
    assert source.policy.redistribution_policy == "user_supplied"


def test_discover_version_reads_payload_metadata(case):
    source_cls, _, artifact, expected_version = case
    assert source_cls(artifact_path=artifact).discover_version(staging_root=artifact.parent) == (
        expected_version
    )


def test_discover_version_prefers_operator_pin(case):
    source_cls, _, artifact, _ = case
    (artifact.parent / "VERSION").write_text("2026-12-01\n", encoding="utf-8")
    assert (
        source_cls(artifact_path=artifact).discover_version(staging_root=artifact.parent)
        == "2026-12-01"
    )


def test_discover_version_falls_back_to_content_token(case):
    source_cls, source_id, _, _ = case
    fixture = Path("tests/fixtures/biomed") / source_id / "minimal.json"
    source = source_cls(artifact_path=fixture)
    version = source.discover_version(staging_root=fixture.parent)
    assert version.startswith("sha256-")
    assert len(version) == len("sha256-") + 12


def test_discover_version_without_artifact_names_expected_path(case, tmp_path: Path):
    source_cls, _, _, _ = case
    source = source_cls(artifact_path=tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError, match="artifact not found"):
        source.discover_version(staging_root=tmp_path)


def test_dry_run_fetch_copies_nothing(case, tmp_path: Path):
    source_cls, _, artifact, _ = case
    root = source_cls(artifact_path=artifact).fetch(
        staging_root=tmp_path / "staging", version="v1", dry_run=True
    )
    assert root == artifact.parent
    assert not (tmp_path / "staging" / "v1").exists()


def test_publish_fetch_stages_artifact_and_pin(case, tmp_path: Path):
    source_cls, _, artifact, _ = case
    (artifact.parent / "VERSION").write_text("v9\n", encoding="utf-8")
    root = source_cls(artifact_path=artifact).fetch(
        staging_root=tmp_path / "staging", version="v9", dry_run=False
    )
    assert (root / "v9" / artifact.name).is_file()
    assert (root / "v9" / "VERSION").read_text(encoding="utf-8").strip() == "v9"


def test_missing_artifact_raises(case, tmp_path: Path):
    source_cls, _, _, _ = case
    source = source_cls(artifact_path=tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError, match="operator-supplied"):
        source.fetch(staging_root=tmp_path / "staging", version="v1", dry_run=False)


def test_verify_returns_checksums(case):
    source_cls, _, artifact, _ = case
    checksums = source_cls(artifact_path=artifact).verify(artifact.parent)
    assert checksums[artifact.name].startswith("sha256:")


def test_verify_rejects_empty_root(case, tmp_path: Path):
    source_cls, _, _, _ = case
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="No .* JSON artifact"):
        source_cls(artifact_path=tmp_path / "absent.json").verify(empty)


def test_normalize_produces_claims_and_evidence(case):
    source_cls, _, artifact, _ = case
    bundle = source_cls(artifact_path=artifact).normalize(artifact.parent, version="v1")
    assert bundle.counts.claims >= 1
    assert bundle.counts.evidence >= 1
    assert bundle.snapshot.version == "v1"


def test_normalize_is_deterministic(case):
    source_cls, _, artifact, _ = case
    source = source_cls(artifact_path=artifact)
    first = source.normalize(artifact.parent, version="v1")
    second = source.normalize(artifact.parent, version="v1")
    assert first.snapshot.checksum == second.snapshot.checksum
    assert [claim.id for claim in first.claims] == [claim.id for claim in second.claims]
    assert [item.id for item in first.evidence] == [item.id for item in second.evidence]


def test_provenance_records_source_identity(case):
    source_cls, source_id, artifact, _ = case
    source = source_cls(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    provenance = source.build_provenance(
        bundle, stages_completed=["discover_version", "verify", "normalize"]
    )
    assert provenance.source_id == source_id
    assert provenance.resource_name == source_id
    assert provenance.importer_name == source_cls.__name__
    assert provenance.checksum == bundle.snapshot.checksum
    assert provenance.manifest_fingerprint


def test_diff_detects_checksum_change(case):
    source_cls, _, artifact, _ = case
    source = source_cls(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    unchanged = source.diff(
        bundle, previous_checksum=bundle.snapshot.checksum, previous_counts=None
    )
    assert unchanged.changed is False
    changed = source.diff(bundle, previous_checksum="sha256:older", previous_counts={"claims": 0})
    assert changed.changed is True
    assert changed.counts_delta["claims"] == bundle.counts.claims


def test_source_is_registered(case):
    _, source_id, _, _ = case
    assert source_id in list_sources()
    assert get_sync_source(source_id).source_id == source_id
    row = next(entry for entry in SOURCE_MATRIX if entry.source == source_id)
    assert "SyncSource" in row.adapter
    assert row.tests == "tests/biomed/sync/test_json_sources_sync.py"


def test_sync_service_dry_run_completes(case, repository, tmp_path: Path):
    from med_research.biomed.sync.lifecycle import SyncService
    from med_research.biomed.sync.models import SyncStage

    _, source_id, _, _ = case
    service = SyncService(repository, staging_root=tmp_path / "staging")
    report = service.run(source_id, dry_run=True, publish=False)
    assert report.succeeded, report.error
    stages = [item.stage for item in report.stages]
    assert SyncStage.DISCOVER_VERSION in stages
    assert SyncStage.VERIFY in stages
    assert SyncStage.NORMALIZE in stages
    assert report.provenance is not None
    assert report.provenance.source_id == source_id
