"""OpenFDA sync source backed by an operator-supplied JSON artifact."""

from __future__ import annotations

from pathlib import Path

from med_research.biomed.imports.contracts import ImportAdapter
from med_research.biomed.imports.openfda_adapter import OpenFDAImportAdapter
from med_research.biomed.sync.sources.json_artifact import JsonArtifactSyncSource


class OpenFDASyncSource(JsonArtifactSyncSource):
    """Sync lifecycle for OpenFDA adverse-event and label-indication imports."""

    source_id = "openfda"
    resource_name = "openfda"
    DEFAULT_ARTIFACT_DIR = Path("data/bulk/openfda")
    FIXTURE_PATH = Path("tests/fixtures/biomed/openfda/minimal.json")
    LICENSE_ID = "US-public-domain"
    LICENSE_URL = "https://open.fda.gov/"
    VERSION_METADATA_PATHS = ("meta.last_updated", "meta.version")

    def _adapter(self) -> ImportAdapter:
        return OpenFDAImportAdapter()
