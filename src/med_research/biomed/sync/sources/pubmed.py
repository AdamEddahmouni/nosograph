"""PubMed literature-corpus sync source.

Retrieval stays in the literature pipeline (Entrez/Europe PMC, owned by
``pipeline.literature_mining``); this source versions the *persisted corpus
snapshot* so downstream imports are reproducible. The artifact is
operator-supplied (``data/bulk/pubmed/*.json`` by default) and staged as-is;
the sync lifecycle adds version discovery, artifact verification, provenance,
and the corpus normalization that
:class:`~med_research.biomed.imports.pubmed_corpus_adapter.PubMedCorpusAdapter`
already owns.

Version semantics are deliberately conservative:

* an explicit operator pin (``VERSION`` next to the artifact, or in
  ``data/bulk/pubmed/``) wins;
* otherwise the corpus's own ``release`` / ``retrieved_at`` / ``version``
  field is used, because it names the retrieval snapshot;
* otherwise the artifact's mtime in nanoseconds is used as a local token;
* when no artifact exists at all, :meth:`PubMedSyncSource.discover_version`
  raises instead of inventing an upstream release number.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

from med_research.biomed.identifiers import fingerprint_json
from med_research.biomed.imports.models import ImportBundle, _artifact_checksum
from med_research.biomed.imports.pubmed_corpus_adapter import PubMedCorpusAdapter
from med_research.biomed.models import ResourcePolicy
from med_research.biomed.sync.models import SyncDiff, SyncProvenance, SyncStage
from med_research.timeutil import utc_now

_VERSION_FIELDS = ("release", "retrieved_at", "version")


class PubMedSyncSource:
    """Sync lifecycle for the persistent PubMed literature corpus."""

    source_id = "pubmed"
    resource_name = "pubmed"

    DEFAULT_ARTIFACT_DIR = Path("data/bulk/pubmed")
    VERSION_PIN_NAME = "VERSION"
    IMPORTER_VERSION = "1.0.0"

    def __init__(
        self,
        *,
        artifact_path: Path | None = None,
        fixtures_root: Path | None = None,
        fetcher: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._artifact_path = artifact_path
        self._fixtures_root = fixtures_root or Path("tests/fixtures/biomed/pubmed")
        self._fetcher = fetcher

    def _ensure_artifact(self) -> Path | None:
        """Hybrid mode: retrieve the corpus once when no snapshot exists, then pin it.

        With a ``fetcher`` configured, a missing artifact is fetched and written
        to :attr:`artifact_path` exactly once; every later run reads the pin, so
        the corpus is reproducible after the first retrieval.
        """
        artifact = self.artifact_path
        if artifact.is_file():
            return artifact
        if self._fetcher is None:
            return None
        payload = self._fetcher()
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return artifact

    @property
    def artifact_path(self) -> Path:
        """Operator artifact when configured, else the first bulk file, else the fixture."""
        if self._artifact_path is not None:
            return self._artifact_path
        if self.DEFAULT_ARTIFACT_DIR.is_dir():
            candidates = sorted(self.DEFAULT_ARTIFACT_DIR.glob("*.json"))
            if candidates:
                return candidates[0]
        return self._fixtures_root / "minimal.json"

    @property
    def policy(self) -> ResourcePolicy:
        return ResourcePolicy(
            resource_name=self.resource_name,
            license_id="NCBI-terms",
            license_url="https://www.ncbi.nlm.nih.gov/home/about/policies/",
            redistribution_policy="user_supplied",
        )

    def discover_version(self, *, staging_root: Path) -> str:
        """Return the operator pin, an in-artifact release, or an mtime token."""
        del staging_root
        artifact = self._ensure_artifact()
        if artifact is None:
            raise FileNotFoundError(
                f"PubMed corpus artifact not found at {self.artifact_path}. Persist a corpus "
                f"snapshot there, configure a fetcher, add a {self.VERSION_PIN_NAME} pin file, "
                "or pass artifact_path=..."
            )
        pin = self._version_pin(artifact)
        if pin is not None:
            version = pin.read_text(encoding="utf-8").strip()
            if version:
                return version
        release = self._artifact_release(artifact)
        if release:
            return release
        return f"mtime-{artifact.stat().st_mtime_ns}"

    def fetch(self, *, staging_root: Path, version: str, dry_run: bool) -> Path:
        """Stage the pinned corpus. Retrieval happens at most once (hybrid mode)."""
        artifact = self._ensure_artifact()
        if artifact is None:
            raise FileNotFoundError(
                f"PubMed corpus artifact not found at {self.artifact_path}; retrieval belongs "
                "to the literature pipeline and the corpus snapshot is operator-supplied"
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
        """Checksum the staged corpus snapshot (and the version pin when present)."""
        artifact = self._locate_artifact(artifact_root)
        if artifact is None:
            raise ValueError(
                f"No PubMed corpus artifact found under {artifact_root}; expected a .json snapshot"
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
        """Delegate parsing to ``PubMedCorpusAdapter`` so rules stay single-sourced."""
        artifact = self._locate_artifact(artifact_root)
        if artifact is None:
            raise FileNotFoundError(
                f"No PubMed corpus artifact under {artifact_root}; "
                f"cannot normalize version {version}"
            )
        return PubMedCorpusAdapter().parse(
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
            "entities": bundle.counts.entities,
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
            importer_name="PubMedSyncSource",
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
        """Best-effort release identifier carried inside the corpus snapshot."""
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
            return artifact_root if artifact_root.suffix == ".json" else None
        if not artifact_root.is_dir():
            return None
        candidates = sorted(artifact_root.glob("*.json")) + sorted(artifact_root.glob("*/*.json"))
        return candidates[0] if candidates else None
