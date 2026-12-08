"""Inventory of biomedical upstream sources and sync metadata."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceMatrixEntry:
    source: str
    domain: str
    adapter: str
    access: str
    version_mechanism: str
    license: str
    cache: str
    transforms: str
    provenance: str
    tests: str


SOURCE_MATRIX: tuple[SourceMatrixEntry, ...] = (
    SourceMatrixEntry(
        source="mondo",
        domain="disease ontology",
        adapter="MondoAdapter + MondoSyncSource",
        access="operator-supplied local OBO-JSON artifact (no download automation)",
        version_mechanism="meta.version in artifact, else VERSION pin",
        license="CC-BY-4.0",
        cache="snapshot checksum in SQLite + SyncProvenance",
        transforms="condition entities, IS_A claims, published xrefs, obsolescence metadata",
        provenance="ResourceSnapshot + SyncReport fingerprint",
        tests="tests/biomed/sync/test_mondo_sync.py",
    ),
    SourceMatrixEntry(
        source="hp / hpo",
        domain="phenotype ontology",
        adapter="HpoOntologyAdapter",
        access="local OBO-JSON artifact",
        version_mechanism="meta.version in artifact",
        license="HPO-custom",
        cache="snapshot checksum",
        transforms="phenotype entities, IS_A hierarchy",
        provenance="ResourceSnapshot",
        tests="tests/biomed/imports/test_hpo_adapter.py",
    ),
    SourceMatrixEntry(
        source="hpoa",
        domain="disease-phenotype annotations",
        adapter="HpoAnnotationAdapter + HpoaSyncSource",
        access="operator-supplied local TSV artifact (no download automation)",
        version_mechanism="VERSION pin, else artifact mtime token",
        license="HPO-custom",
        cache="snapshot checksum + SyncProvenance",
        transforms="HAS_PHENOTYPE claims + supporting/contradictory evidence",
        provenance="SyncReport + ClaimEvidence.source_record_id",
        tests="tests/biomed/sync/test_hpoa_sync.py",
    ),
    SourceMatrixEntry(
        source="go",
        domain="gene function ontology",
        adapter="GOImportAdapter + GOSyncSource",
        access="local JSON/OBO/GAF artifact",
        version_mechanism="data-version / meta.version / operator pin",
        license="CC-BY-4.0",
        cache="snapshot checksum + SyncProvenance",
        transforms="pathway/function entities",
        provenance="SyncReport + ResourceSnapshot",
        tests="tests/biomed/sync/test_go_sync.py",
    ),
    SourceMatrixEntry(
        source="reactome",
        domain="pathways",
        adapter="ReactomeImportAdapter + ReactomeSyncSource",
        access="local JSON/TSV artifact",
        version_mechanism="release tag in artifact / operator pin",
        license="CC-BY-4.0",
        cache="snapshot checksum + SyncProvenance",
        transforms="INVOLVES_PATHWAY claims",
        provenance="SyncReport + ClaimEvidence",
        tests="tests/biomed/sync/test_reactome_sync.py",
    ),
    SourceMatrixEntry(
        source="uberon",
        domain="anatomy",
        adapter="UberonImportAdapter",
        access="local OBO-JSON artifact",
        version_mechanism="meta.version",
        license="CC-BY-4.0",
        cache="snapshot checksum",
        transforms="anatomy entities",
        provenance="ResourceSnapshot",
        tests="tests/biomed/imports/test_uberon_adapter.py",
    ),
    SourceMatrixEntry(
        source="clinvar",
        domain="variant-disease",
        adapter="ClinVarImportAdapter + ClinVarSyncSource",
        access="local JSON/TSV artifact",
        version_mechanism="release date in artifact / operator pin",
        license="NCBI-ClinVar",
        cache="snapshot checksum + SyncProvenance",
        transforms="gene association claims",
        provenance="SyncReport + ClaimEvidence",
        tests="tests/biomed/sync/test_clinvar_sync.py",
    ),
    SourceMatrixEntry(
        source="gwas_catalog",
        domain="gene-disease associations",
        adapter="GwasCatalogImportAdapter + GwasCatalogSyncSource",
        access="operator-supplied TSV/JSON export (no download automation)",
        version_mechanism="release in artifact / operator pin, else mtime token",
        license="EMBL-EBI-ToU",
        cache="snapshot checksum + SyncProvenance",
        transforms="ASSOCIATED_WITH_GENE claims + supporting evidence",
        provenance="SyncReport + ClaimEvidence.source_record_id",
        tests="tests/biomed/sync/test_gwas_catalog_sync.py",
    ),
    SourceMatrixEntry(
        source="openfda",
        domain="drug labels",
        adapter="OpenFDAImportAdapter",
        access="local JSON artifact",
        version_mechanism="operator pin",
        license="US-public-domain",
        cache="snapshot checksum",
        transforms="TREATED_BY intervention claims",
        provenance="ClaimEvidence",
        tests="tests/biomed/imports/test_clinvar_openfda_cli.py",
    ),
    SourceMatrixEntry(
        source="open_targets",
        domain="target-disease associations",
        adapter="OpenTargetsImportAdapter + OpenTargetsSyncSource",
        access="FTP parquet bulk + GraphQL live fallback",
        version_mechanism="bulk manifest.version (e.g. 25.03)",
        license="Open-Targets-data",
        cache="parquet checksums + SyncProvenance",
        transforms="gene/phenotype/intervention claims via EFO→MONDO join",
        provenance="SyncReport + ClaimEvidence (association scores)",
        tests="tests/biomed/sync/test_opentargets_sync.py",
    ),
    SourceMatrixEntry(
        source="pubmed",
        domain="literature",
        adapter="pipeline/evidence_workspace/sources + PubMedCorpusAdapter + PubMedSyncSource",
        access="operator-supplied corpus snapshot (retrieved upstream via Entrez/Europe PMC)",
        version_mechanism="corpus release / retrieved_at, operator pin, else mtime token",
        license="NCBI-terms",
        cache="snapshot checksum + SyncProvenance",
        transforms="literature gene-disease claims (ASSOCIATED_WITH_GENE) with PMID evidence",
        provenance="SyncReport + ClaimEvidence.source_record_id",
        tests="tests/biomed/sync/test_pubmed_sync.py",
    ),
    SourceMatrixEntry(
        source="clinicaltrials_gov",
        domain="trials",
        adapter="pipeline/external/clinicaltrials",
        access="ClinicalTrials.gov v2 API",
        version_mechanism="live API",
        license="CT.gov-terms",
        cache="pipeline cache",
        transforms="trial EvidenceRecord",
        provenance="build_provenance()",
        tests="tests/test_pipeline_contracts.py",
    ),
    SourceMatrixEntry(
        source="chembl / pubchem",
        domain="compounds",
        adapter="ChEMBLImportAdapter / PubChemImportAdapter",
        access="local JSON or live API",
        version_mechanism="release / operator pin",
        license="EBI-ChEMBL / NCBI-PubChem",
        cache="snapshot or live cache",
        transforms="intervention entities",
        provenance="ResourceSnapshot",
        tests="tests/biomed/test_live_api_adapters.py",
    ),
    SourceMatrixEntry(
        source="legacy curated modules",
        domain="disease KG projections",
        adapter="LegacyMigrationAdapter",
        access="repo disease JSON bundles",
        version_mechanism="git commit short hash",
        license="Apache-2.0 (repo) + upstream refs",
        cache="legacy-curated snapshot",
        transforms="claims from relationships.json",
        provenance="ResourceSnapshot + parity report",
        tests="tests/biomed/legacy/test_adapter.py",
    ),
)


# Declared sync inventory; keep in step with ``sync.lifecycle._SYNC_SOURCES``.
SYNCABLE_SOURCES: tuple[str, ...] = (
    "clinvar",
    "go",
    "gwas_catalog",
    "hpoa",
    "mondo",
    "open_targets",
    "pubmed",
    "reactome",
)


def list_syncable_sources() -> list[str]:
    """Return the registered sync sources in deterministic order."""
    return sorted(SYNCABLE_SOURCES)
