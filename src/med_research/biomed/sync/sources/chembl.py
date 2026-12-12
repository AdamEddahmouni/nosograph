"""ChEMBL sync source backed by an operator-supplied JSON artifact."""

from __future__ import annotations

from pathlib import Path

from med_research.biomed.imports.chembl_adapter import ChEMBLImportAdapter
from med_research.biomed.imports.contracts import ImportAdapter
from med_research.biomed.sync.sources.json_artifact import JsonArtifactSyncSource


class ChEMBLSyncSource(JsonArtifactSyncSource):
    """Sync lifecycle for ChEMBL drug-target bioactivity imports."""

    source_id = "chembl"
    resource_name = "chembl"
    DEFAULT_ARTIFACT_DIR = Path("data/bulk/chembl")
    FIXTURE_PATH = Path("tests/fixtures/biomed/chembl/minimal.json")
    LICENSE_ID = "EBI-ChEMBL"
    LICENSE_URL = "https://chembl.gitbook.io/chembl-interface-documentation/about"
    VERSION_METADATA_PATHS = ("chembl_release", "release", "version")

    def _adapter(self) -> ImportAdapter:
        return ChEMBLImportAdapter()
