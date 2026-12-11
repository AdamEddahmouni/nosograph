"""Shared sync lifecycle for operator-supplied JSON biomedical artifacts.

OpenFDA, ChEMBL and PubChem are imported from local JSON artifacts; like HPOA
they have no automated download path in NosoGraph. This base adds the lifecycle
around the existing import adapters: upstream version discovery, artifact
staging and verification, normalization, diff and provenance. The adapter stays
the single owner of parsing and mapping rules.

Version discovery is conservative and never invents a release:

1. an explicit ``VERSION`` pin next to the artifact wins;
2. otherwise a release recorded inside the JSON payload is used;
3. otherwise a short content token (``sha256-<12 hex>``) identifies the artifact.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Mapping

from med_research.biomed.identifiers import fingerprint_json
from med_research.biomed.imports.contracts import ImportAdapter
from med_research.biomed.imports.models import ImportBundle, _artifact_checksum
from med_research.biomed.models import ResourcePolicy
from med_research.biomed.sync.models import SyncDiff, SyncProvenance, SyncStage
from med_research.timeutil import utc_now

__all__ = ["JsonArtifactSyncSource"]


def _lookup(payload: Any, dotted: str) -> Any:
    """Follow a dotted path through nested mappings, returning None when absent."""
    current = payload
    for part in dotted.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


class JsonArtifactSyncSource:
    """Stage, verify and normalize one operator-supplied JSON artifact."""

    source_id: str = ""
    resource_name: str = ""
    DEFAULT_ARTIFACT_DIR: Path = Path("data/bulk")
    FIXTURE_PATH: Path = Path("tests/fixtures/biomed")
    LICENSE_ID: str = "unknown"
    LICENSE_URL: str = ""
    REDISTRIBUTION_POLICY: str = "user_supplied"
    VERSION_PIN_NAME: str = "VERSION"
    #: Candidate dotted paths to the upstream release inside the payload.
    VERSION_METADATA_PATHS: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        artifact_path: Path | None = None,
        fixtures_root: Path | None = None,
    ) -> None:
        self._artifact_path = artifact_path
        self._fixtures_root = fixtures_root

    def _adapter(self) -> ImportAdapter:
        raise NotImplementedError

    @property
    def artifact_path(self) -> Path:
        """Operator artifact when configured, else the first bulk JSON, else the fixture."""
        if self._artifact_path is not None:
            return self._artifact_path
        if self.DEFAULT_ARTIFACT_DIR.is_dir():
            candidates = sorted(self.DEFAULT_ARTIFACT_DIR.glob("*.json"))
            if candidates:
                return candidates[0]
        if self._fixtures_root is not None:
            return self._fixtures_root / self.FIXTURE_PATH.name
        return self.FIXTURE_PATH

    @property
    def policy(self) -> ResourcePolicy:
        return ResourcePolicy(
            resource_name=self.resource_name,
            license_id=self.LICENSE_ID,
            license_url=self.LICENSE_URL,
            redistribution_policy=self.REDISTRIBUTION_POLICY,
        )

    def discover_version(self, *, staging_root: Path) -> str:
        """Return the operator pin, an in-payload release, or a content token."""
        artifact = self.artifact_path
        pin = self._version_pin(artifact)
        if pin is not None:
            pinned = pin.read_text(encoding="utf-8").strip()
            if pinned:
                return pinned
        if not artifact.is_file():
            raise FileNotFoundError(
                f"{self.source_id} artifact not found at {artifact}. Place the JSON artifact "
                f"there, add a {self.VERSION_PIN_NAME} pin file, or pass artifact_path=..."
            )
        payload = json.loads(artifact.read_text(encoding="utf-8"))
        for dotted in self.VERSION_METADATA_PATHS:
            value = _lookup(payload, dotted)
            if value not in (None, ""):
                return str(value)
        digest = _artifact_checksum(artifact).split(":", 1)[-1]
        return f"sha256-{digest[:12]}"

    def fetch(self, *, staging_root: Path, version: str, dry_run: bool) -> Path:
        """Stage the operator artifact; these sources are never downloaded."""
        artifact = self.artifact_path
        if not artifact.is_file():
            raise FileNotFoundError(
                f"{self.source_id} artifact not found at {artifact}; it is operator-supplied "
                "and NosoGraph does not download it automatically"
            )
        if dry_run:
            return artifact.parent
        target_dir = staging_root / version
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(artifact, target_dir / artifact.name)
        pin = self._version_pin(artifact)
        if pin is not None:
            shutil.copy2(pin, target_dir / self.VERSION_PIN_NAME)
        return staging_root

    def verify(self, artifact_root: Path) -> dict[str, str]:
        """Checksum the staged JSON (and the version pin when present)."""
        artifact = self._locate_json(artifact_root)
        if artifact is None:
            raise ValueError(f"No {self.source_id} JSON artifact found under {artifact_root}")
        checksums = {artifact.name: _artifact_checksum(artifact)}
        pin = artifact_root / self.VERSION_PIN_NAME
        if pin.is_file():
            checksums[self.VERSION_PIN_NAME] = _artifact_checksum(pin)
        return checksums

    def normalize(
        self,
        artifact_root: Path,
        *,
        version: str,
        mondo_mappings: dict[str, str] | None = None,
    ) -> ImportBundle:
        """Delegate parsing to the import adapter so mapping rules stay single-sourced."""
        artifact = self._locate_json(artifact_root)
        if artifact is None:
            raise FileNotFoundError(
                f"No {self.source_id} JSON under {artifact_root}; cannot normalize version {version}"
            )
        return self._adapter().parse(
            artifact,
            self.policy,
            version=version,
            mondo_mappings=mondo_mappings,
        )

    def diff(
        self,
        bundle: ImportBundle,
        *,
        previous_checksum: str | None,
        previous_counts: dict[str, int] | None,
    ) -> SyncDiff:
        current_counts = {"claims": bundle.counts.claims, "evidence": bundle.counts.evidence}
        counts_delta: dict[str, int] = {}
        if previous_counts:
            for key, value in current_counts.items():
                counts_delta[key] = value - int(previous_counts.get(key, 0))
        changed = previous_checksum != bundle.snapshot.checksum
        return SyncDiff(
            previous_checksum=previous_checksum,
            current_checksum=bundle.snapshot.checksum,
            counts_delta=counts_delta,
            changed=changed or bool(counts_delta),
        )

    def build_provenance(
        self,
        bundle: ImportBundle,
        *,
        stages_completed: list[str],
    ) -> SyncProvenance:
        payload = {
            "resource_name": bundle.snapshot.resource_name,
            "version": bundle.snapshot.version,
            "checksum": bundle.snapshot.checksum,
            "counts": bundle.counts.model_dump(),
            "stages": stages_completed,
        }
        return SyncProvenance(
            source_id=self.source_id,
            resource_name=self.resource_name,
            upstream_version=bundle.snapshot.upstream_version or bundle.snapshot.version,
            checksum=bundle.snapshot.checksum,
            snapshot_id=bundle.snapshot.id,
            manifest_fingerprint=fingerprint_json(payload),
            retrieved_at=utc_now(),
            importer_name=type(self).__name__,
            importer_version="1.0.0",
            stages_completed=[SyncStage(item) for item in stages_completed],
        )

    def _version_pin_candidates(self, artifact: Path) -> list[Path]:
        candidates = [artifact.parent / self.VERSION_PIN_NAME]
        bulk_pin = self.DEFAULT_ARTIFACT_DIR / self.VERSION_PIN_NAME
        if bulk_pin not in candidates:
            candidates.append(bulk_pin)
        return candidates

    def _version_pin(self, artifact: Path) -> Path | None:
        for candidate in self._version_pin_candidates(artifact):
            if candidate.is_file():
                return candidate
        return None

    @staticmethod
    def _locate_json(artifact_root: Path) -> Path | None:
        if artifact_root.is_file():
            return artifact_root if artifact_root.suffix == ".json" else None
        if not artifact_root.is_dir():
            return None
        candidates = sorted(artifact_root.glob("*.json")) + sorted(artifact_root.glob("*/*.json"))
        return candidates[0] if candidates else None
