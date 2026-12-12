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
        adapter="GOImportAdapter",
        access="local JSON artifact",
        version_mechanism="meta.version",
        license="CC-BY-4.0",
        cache="snapshot checksum",
        transforms="pathway/function entities",
        provenance="ResourceSnapshot",
        tests="tests/biomed/imports/test_go_adapter.py",
    ),
    SourceMatrixEntry(
        source="reactome",
        domain="pathways",
        adapter="ReactomeImportAdapter",
        access="local JSON artifact",
        version_mechanism="release tag in artifact",
        license="CC-BY-4.0",
        cache="snapshot checksum",
        transforms="INVOLVES_PATHWAY claims",
        provenance="ClaimEvidence",
        tests="tests/biomed/imports/test_reactome_adapter.py",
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
        adapter="ClinVarImportAdapter",
        access="local JSON artifact",
        version_mechanism="release date in artifact",
        license="NCBI-ClinVar",
        cache="snapshot checksum",
        transforms="gene association claims",
        provenance="ClaimEvidence",
        tests="tests/biomed/imports/test_clinvar_openfda_cli.py",
    ),
    SourceMatrixEntry(
        source="openfda",
        domain="drug labels",
        adapter="OpenFDAImportAdapter + OpenFDASyncSource",
        access="operator-supplied local JSON artifact (no download automation)",
        version_mechanism="meta.last_updated in artifact, else content token",
        license="US-public-domain",
        cache="snapshot checksum + SyncProvenance",
        transforms="TREATED_BY intervention claims",
        provenance="SyncReport + ClaimEvidence",
        tests="tests/biomed/sync/test_json_sources_sync.py",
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
        adapter="pipeline/evidence_workspace/sources",
        access="Entrez API (ENTREZ_EMAIL)",
        version_mechanism="live retrieval timestamp",
        license="NCBI-terms",
        cache="pipeline cache dir",
        transforms="EvidenceRecord → Claim (workspace)",
        provenance="build_provenance() fingerprint",
        tests="tests/test_evidence_gatherer.py",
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
        source="chembl",
        domain="compounds",
        adapter="ChEMBLImportAdapter + ChEMBLSyncSource",
        access="operator-supplied local JSON artifact (no download automation)",
        version_mechanism="chembl_release in artifact, else content token",
        license="EBI-ChEMBL",
        cache="snapshot checksum + SyncProvenance",
        transforms="intervention/gene entities + TREATED_BY claims",
        provenance="SyncReport + ClaimEvidence",
        tests="tests/biomed/sync/test_json_sources_sync.py",
    ),
    SourceMatrixEntry(
        source="pubchem",
        domain="compounds",
        adapter="PubChemImportAdapter + PubChemSyncSource",
        access="operator-supplied local JSON artifact (no download automation)",
        version_mechanism="Release in artifact, else content token",
        license="NCBI-PubChem",
        cache="snapshot checksum + SyncProvenance",
        transforms="intervention/gene entities + TREATED_BY claims",
        provenance="SyncReport + ClaimEvidence",
        tests="tests/biomed/sync/test_json_sources_sync.py",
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
    "chembl",
    "hpoa",
    "mondo",
    "open_targets",
    "openfda",
    "pubchem",
)


def list_syncable_sources() -> list[str]:
    """Return the registered sync sources in deterministic order."""
    return sorted(SYNCABLE_SOURCES)
