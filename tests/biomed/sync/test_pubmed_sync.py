"""Fixture-backed tests for the PubMed corpus sync source.

No network, no live APIs: every case uses a small persisted corpus snapshot in
a temporary directory and exercises the sync lifecycle directly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.biomed.models import EntityType, Predicate
from med_research.biomed.sync import get_sync_source, list_sources
from med_research.biomed.sync.contracts import SyncSource
from med_research.biomed.sync.registry import SOURCE_MATRIX, list_syncable_sources
from med_research.biomed.sync.sources.pubmed import PubMedSyncSource

pytestmark = pytest.mark.unit

FIXTURE = Path("tests/fixtures/biomed/pubmed/minimal.json")


@pytest.fixture
def artifact(tmp_path: Path) -> Path:
    path = tmp_path / "pubmed_corpus.json"
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_source_satisfies_sync_protocol(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    assert isinstance(source, SyncSource)
    assert source.source_id == "pubmed"
    assert source.policy.resource_name == "pubmed"
    assert source.policy.license_id == "NCBI-terms"
    assert source.policy.redistribution_policy == "user_supplied"


def test_discover_version_prefers_operator_pin(artifact: Path) -> None:
    (artifact.parent / "VERSION").write_text("2026-12-01\n", encoding="utf-8")
    source = PubMedSyncSource(artifact_path=artifact)
    assert source.discover_version(staging_root=artifact.parent) == "2026-12-01"


def test_discover_version_uses_corpus_release(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    assert source.discover_version(staging_root=artifact.parent) == "2026-11-01"


def test_discover_version_falls_back_to_mtime(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps({"diseases": {}}), encoding="utf-8")
    source = PubMedSyncSource(artifact_path=path)
    assert source.discover_version(staging_root=tmp_path) == f"mtime-{path.stat().st_mtime_ns}"


def test_discover_version_without_artifact_names_expected_path(tmp_path: Path) -> None:
    source = PubMedSyncSource(artifact_path=tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError, match="PubMed corpus artifact not found"):
        source.discover_version(staging_root=tmp_path)


def test_dry_run_fetch_copies_nothing(artifact: Path, tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    source = PubMedSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="v1", dry_run=True)
    assert root == artifact.parent
    assert not (staging / "v1").exists()


def test_publish_fetch_stages_artifact_and_pin(artifact: Path, tmp_path: Path) -> None:
    (artifact.parent / "VERSION").write_text("v1\n", encoding="utf-8")
    staging = tmp_path / "staging"
    source = PubMedSyncSource(artifact_path=artifact)
    root = source.fetch(staging_root=staging, version="v1", dry_run=False)
    assert (root / "v1" / "pubmed_corpus.json").is_file()
    pin = root / "v1" / "VERSION"
    assert pin.read_text(encoding="utf-8").strip() == "v1"


def test_missing_artifact_raises_file_not_found(tmp_path: Path) -> None:
    source = PubMedSyncSource(artifact_path=tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError, match="PubMed corpus artifact not found"):
        source.fetch(staging_root=tmp_path / "staging", version="v1", dry_run=False)


def test_verify_returns_checksums(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    checksums = source.verify(artifact.parent)
    assert checksums["pubmed_corpus.json"].startswith("sha256:")


def test_verify_rejects_empty_root(tmp_path: Path) -> None:
    source = PubMedSyncSource(artifact_path=tmp_path / "absent.json")
    with pytest.raises(ValueError, match="No PubMed corpus artifact"):
        source.verify(tmp_path)


def test_normalize_builds_claims_and_pmid_evidence(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")

    assert bundle.snapshot.resource_name == "pubmed"
    assert bundle.snapshot.version == "v1"
    conditions = {
        entity.primary_curie
        for entity in bundle.entities
        if entity.entity_type == EntityType.CONDITION
    }
    assert conditions == {"MONDO:0007915", "EFO:0000685"}
    assert {claim.predicate for claim in bundle.claims} == {Predicate.ASSOCIATED_WITH_GENE}
    pairs = {(claim.subject_curie, claim.object_curie) for claim in bundle.claims}
    assert ("MONDO:0007915", "HGNC:STAT4") in pairs
    assert ("MONDO:0007915", "HGNC:IRF5") in pairs
    assert ("EFO:0000685", "HGNC:PTPN22") in pairs
    pmid_refs = {evidence.source_record_id for evidence in bundle.evidence}
    assert "PMID:26502338" in pmid_refs
    codes = {warning.code for warning in bundle.warnings}
    assert "skipped_article_no_genes" in codes


def test_mondo_mapping_joins_efo_condition(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    bundle = source.normalize(
        artifact.parent, version="v1", mondo_mappings={"EFO:0000685": "MONDO:0008383"}
    )
    subjects = {claim.subject_curie for claim in bundle.claims}
    assert "MONDO:0008383" in subjects
    assert "EFO:0000685" not in subjects


def test_normalize_is_deterministic(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    first = source.normalize(artifact.parent, version="v1")
    second = source.normalize(artifact.parent, version="v1")
    assert first.snapshot.checksum == second.snapshot.checksum
    assert [entity.id for entity in first.entities] == [entity.id for entity in second.entities]
    assert [claim.id for claim in first.claims] == [claim.id for claim in second.claims]


def test_provenance_records_source_identity(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")
    provenance = source.build_provenance(
        bundle, stages_completed=["discover_version", "verify", "normalize"]
    )
    assert provenance.source_id == "pubmed"
    assert provenance.resource_name == "pubmed"
    assert provenance.importer_name == "PubMedSyncSource"
    assert provenance.checksum == bundle.snapshot.checksum
    assert provenance.manifest_fingerprint


def test_diff_detects_checksum_change(artifact: Path) -> None:
    source = PubMedSyncSource(artifact_path=artifact)
    bundle = source.normalize(artifact.parent, version="v1")

    unchanged = source.diff(
        bundle, previous_checksum=bundle.snapshot.checksum, previous_counts=None
    )
    assert unchanged.changed is False

    changed = source.diff(bundle, previous_checksum="sha256:older", previous_counts={"claims": 0})
    assert changed.changed is True
    assert changed.counts_delta["claims"] == bundle.counts.claims


def test_sync_registration_includes_pubmed() -> None:
    assert "pubmed" in list_syncable_sources()
    assert "pubmed" in list_sources()
    assert get_sync_source("pubmed").source_id == "pubmed"

    row = next(entry for entry in SOURCE_MATRIX if entry.source == "pubmed")
    assert "PubMedSyncSource" in row.adapter
    assert row.tests == "tests/biomed/sync/test_pubmed_sync.py"


def test_sync_service_dry_run_completes(repository, tmp_path: Path) -> None:
    from med_research.biomed.sync.lifecycle import SyncService
    from med_research.biomed.sync.models import SyncStage

    service = SyncService(repository, staging_root=tmp_path / "staging")
    report = service.run("pubmed", dry_run=True, publish=False)

    assert report.succeeded, report.error
    stages = [item.stage for item in report.stages]
    assert SyncStage.DISCOVER_VERSION in stages
    assert SyncStage.VERIFY in stages
    assert SyncStage.NORMALIZE in stages
    assert SyncStage.DIFF in stages
    assert report.provenance is not None
    assert report.provenance.source_id == "pubmed"


def test_hybrid_fetcher_retrieves_missing_artifact_once(tmp_path: Path) -> None:
    calls: list[int] = []

    def fetcher() -> dict:
        calls.append(1)
        return {
            "release": "live-2026-12-10",
            "diseases": {
                "sle": {
                    "mondo_id": "MONDO:0007915",
                    "disease_name": "Systemic lupus erythematosus",
                    "articles": [{"pmid": "1", "genes": ["STAT4"]}],
                }
            },
        }

    artifact = tmp_path / "corpus.json"
    source = PubMedSyncSource(artifact_path=artifact, fetcher=fetcher)
    assert source.discover_version(staging_root=tmp_path) == "live-2026-12-10"
    assert artifact.is_file()
    # The retrieved corpus is pinned: the fetcher must not run a second time.
    assert source.discover_version(staging_root=tmp_path) == "live-2026-12-10"
    assert len(calls) == 1


def test_without_fetcher_missing_artifact_still_raises(tmp_path: Path) -> None:
    source = PubMedSyncSource(artifact_path=tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError, match="PubMed corpus artifact not found"):
        source.discover_version(staging_root=tmp_path)
