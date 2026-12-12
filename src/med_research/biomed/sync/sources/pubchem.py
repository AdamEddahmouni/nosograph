"""PubChem sync source backed by an operator-supplied JSON artifact."""

from __future__ import annotations

from pathlib import Path

from med_research.biomed.imports.contracts import ImportAdapter
from med_research.biomed.imports.pubchem_adapter import PubChemImportAdapter
from med_research.biomed.sync.sources.json_artifact import JsonArtifactSyncSource


class PubChemSyncSource(JsonArtifactSyncSource):
    """Sync lifecycle for PubChem bioactivity imports."""

    source_id = "pubchem"
    resource_name = "pubchem"
    DEFAULT_ARTIFACT_DIR = Path("data/bulk/pubchem")
    FIXTURE_PATH = Path("tests/fixtures/biomed/pubchem/minimal.json")
    LICENSE_ID = "NCBI-PubChem"
    LICENSE_URL = "https://pubchem.ncbi.nlm.nih.gov/"
    VERSION_METADATA_PATHS = ("Release", "Information.Release", "version")

    def _adapter(self) -> ImportAdapter:
        return PubChemImportAdapter()
