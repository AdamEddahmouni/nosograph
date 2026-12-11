"""GWAS Catalog association sync source.

The GWAS Catalog export is operator-supplied (``data/bulk/gwas_catalog/*.tsv``
or ``*.json`` by default) and staged as-is; the sync lifecycle adds version
discovery, artifact verification, provenance, and the gene-disease
normalization that
:class:`~med_research.biomed.imports.gwas_catalog_adapter.GwasCatalogImportAdapter`
already owns -- this module never re-derives parsing rules.

Version semantics are deliberately conservative:

* an explicit operator pin (``VERSION`` next to the artifact, or in
  ``data/bulk/gwas_catalog/``) wins;
* otherwise a structured JSON artifact's own ``release_date`` / ``release`` /
  ``version`` field is used, because it names the upstream release;
* otherwise the artifact's mtime in nanoseconds is used as a local token;
* when no artifact exists at all, :meth:`GwasCatalogSyncSource.discover_version`
  raises instead of inventing an upstream release number.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from med_research.biomed.identifiers import fingerprint_json
from med_research.biomed.imports.gwas_catalog_adapter import GwasCatalogImportAdapter
from med_research.biomed.imports.models import ImportBundle, _artifact_checksum
from med_research.biomed.models import ResourcePolicy
from med_research.biomed.sync.models import SyncDiff, SyncProvenance, SyncStage
from med_research.timeutil import utc_now

_VERSION_FIELDS = ("release_date", "release", "version")


class GwasCatalogSyncSource:
    """Sync lifecycle for the GWAS Catalog association export."""

    source_id = "gwas_catalog"
    resource_name = "gwas_catalog"

    DEFAULT_ARTIFACT_DIR = Path("data/bulk/gwas_catalog")
    VERSION_PIN_NAME = "VERSION"
    IMPORTER_VERSION = "1.0.0"

    def __init__(
        self,
        *,
        artifact_path: Path | None = None,
        fixtures_root: Path | None = None,
    ) -> None:
        self._artifact_path = artifact_path
        self._fixtures_root = fixtures_root or Path("tests/fixtures/biomed/gwas_catalog")

    @property
    def artifact_path(self) -> Path:
        """Operator artifact when configured, else the first bulk file, else the fixture."""
        if self._artifact_path is not None:
            return self._artifact_path
        if self.DEFAULT_ARTIFACT_DIR.is_dir():
            candidates = sorted(self.DEFAULT_ARTIFACT_DIR.glob("*.tsv")) + sorted(
                self.DEFAULT_ARTIFACT_DIR.glob("*.json")
            )
            if candidates:
                return candidates[0]
        return self._fixtures_root / "minimal.tsv"

    @property
    def policy(self) -> ResourcePolicy:
        return ResourcePolicy(
            resource_name=self.resource_name,
            license_id="EMBL-EBI-ToU",
            license_url="https://www.ebi.ac.uk/about/terms-of-use",
            redistribution_policy="user_supplied",
        )

    def discover_version(self, *, staging_root: Path) -> str:
        """Return the operator pin, an in-artifact release, or an mtime token."""
        del staging_root
        artifact = self.artifact_path
        pin = self._version_pin(artifact)
        if pin is not None:
            version = pin.read_text(encoding="utf-8").strip()
            if version:
                return version
        if artifact.is_file():
            release = self._artifact_release(artifact)
            if release:
                return release
            return f"mtime-{artifact.stat().st_mtime_ns}"
        raise FileNotFoundError(
            f"GWAS Catalog artifact not found at {artifact}. Place the association "
            f"export there, add a {self.VERSION_PIN_NAME} pin file, or pass artifact_path=..."
        )

    def fetch(self, *, staging_root: Path, version: str, dry_run: bool) -> Path:
        """Stage the operator artifact. The GWAS Catalog is never downloaded."""
        artifact = self.artifact_path
        if not artifact.is_file():
            raise FileNotFoundError(
                f"GWAS Catalog artifact not found at {artifact}; it is operator-supplied "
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
        """Checksum the staged GWAS Catalog artifact (and the version pin when present)."""
        artifact = self._locate_artifact(artifact_root)
        if artifact is None:
            raise ValueError(
                f"No GWAS Catalog artifact found under {artifact_root}; "
                "expected a .tsv or .json export"
            )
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
        """Delegate parsing to ``GwasCatalogImportAdapter`` so rules stay single-sourced."""
        artifact = self._locate_artifact(artifact_root)
        if artifact is None:
            raise FileNotFoundError(
                f"No GWAS Catalog artifact under {artifact_root}; "
                f"cannot normalize version {version}"
            )
        return GwasCatalogImportAdapter().parse(
            artifact, self.policy, version=version, mondo_mappings=mondo_mappings
        )

    def diff(
        self,
        bundle: ImportBundle,
        *,
        previous_checksum: str | None,
        previous_counts: dict[str, int] | None,
    ) -> SyncDiff:
        current_counts = {
            "claims": bundle.counts.claims,
            "evidence": bundle.counts.evidence,
        }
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
            importer_name="GwasCatalogSyncSource",
            importer_version=self.IMPORTER_VERSION,
            stages_completed=[SyncStage(item) for item in stages_completed],
        )

    def _version_pin(self, artifact: Path) -> Path | None:
        candidates = [artifact.parent / self.VERSION_PIN_NAME]
        bulk_pin = self.DEFAULT_ARTIFACT_DIR / self.VERSION_PIN_NAME
        if bulk_pin not in candidates:
            candidates.append(bulk_pin)
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    @staticmethod
    def _artifact_release(artifact: Path) -> str:
        """Best-effort release identifier carried inside a structured JSON export."""
        if artifact.suffix.lower() != ".json":
            return ""
        try:
            payload = json.loads(artifact.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return ""
        if not isinstance(payload, dict):
            return ""
        for field in _VERSION_FIELDS:
            value = payload.get(field)
            if isinstance(value, (str, int, float)) and str(value).strip():
                return str(value).strip()
        return ""

    @staticmethod
    def _locate_artifact(artifact_root: Path) -> Path | None:
        if artifact_root.is_file():
            return artifact_root if artifact_root.suffix in {".tsv", ".json"} else None
        if not artifact_root.is_dir():
            return None
        candidates = sorted(artifact_root.glob("*.tsv")) + sorted(artifact_root.glob("*.json"))
        candidates += sorted(artifact_root.glob("*/*.tsv")) + sorted(artifact_root.glob("*/*.json"))
        return candidates[0] if candidates else None
