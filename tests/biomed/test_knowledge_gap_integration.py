"""Integration: imported multi-source evidence feeds the knowledge-gap engine."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.biomed.imports.clinvar_adapter import ClinVarImportAdapter
from med_research.biomed.imports.service import ImportService
from med_research.biomed.knowledge_gaps import KnowledgeGapEngine
from med_research.biomed.knowledge_gaps.models import GAP_CATEGORIES
from med_research.biomed.models import ResourcePolicy
from med_research.biomed.repository import BiomedicalRepository

# The GWAS Catalog and PubMed corpus adapters ship with the sync-lifecycles
# PR (#190); skip this integration module until they are present on the branch.
_gwas_catalog = pytest.importorskip(
    "med_research.biomed.imports.gwas_catalog_adapter",
    reason="GWAS Catalog adapter ships with the sync lifecycles PR (#190)",
)
_pubmed_corpus = pytest.importorskip(
    "med_research.biomed.imports.pubmed_corpus_adapter",
    reason="PubMed corpus adapter ships with the sync lifecycles PR (#190)",
)
GwasCatalogImportAdapter = _gwas_catalog.GwasCatalogImportAdapter
PubMedCorpusAdapter = _pubmed_corpus.PubMedCorpusAdapter

pytestmark = pytest.mark.unit

FIXTURES = Path("tests/fixtures/biomed")
COHORT = ("MONDO:0007915", "MONDO:0008383", "MONDO:0005147")
MONDO_MAPPINGS = {"EFO:0000685": "MONDO:0008383"}


def _policy(name: str) -> ResourcePolicy:
    return ResourcePolicy(
        resource_name=name,
        license_id="test",
        license_url="https://example.org",
        redistribution_policy="user_supplied",
    )


@pytest.fixture
def imported_repository(tmp_path: Path) -> BiomedicalRepository:
    repository = BiomedicalRepository(tmp_path / "biomedical.sqlite3")
    repository.initialize()
    service = ImportService(repository)
    bundles = (
        ClinVarImportAdapter().parse(
            FIXTURES / "clinvar" / "minimal.json", _policy("clinvar"), version="v1"
        ),
        GwasCatalogImportAdapter().parse(
            FIXTURES / "gwas_catalog" / "minimal.tsv",
            _policy("gwas_catalog"),
            version="v1",
            mondo_mappings=MONDO_MAPPINGS,
        ),
        PubMedCorpusAdapter().parse(
            FIXTURES / "pubmed" / "minimal.json",
            _policy("pubmed"),
            version="v1",
            mondo_mappings=MONDO_MAPPINGS,
        ),
    )
    for bundle in bundles:
        service.import_bundle(bundle, activate=True)
    return repository


def test_analysis_is_deterministic(imported_repository: BiomedicalRepository) -> None:
    engine = KnowledgeGapEngine(imported_repository)
    first = engine.analyze_cohort(list(COHORT))
    second = engine.analyze_cohort(list(COHORT))
    assert first.model_dump() == second.model_dump()


def test_coverage_names_every_imported_source(
    imported_repository: BiomedicalRepository,
) -> None:
    cohort = KnowledgeGapEngine(imported_repository).analyze_cohort(list(COHORT))
    sources = {name for report in cohort.reports for name in report.coverage.source_names}
    assert {"clinvar", "gwas_catalog", "pubmed"} <= sources


def test_gaps_are_well_formed(imported_repository: BiomedicalRepository) -> None:
    cohort = KnowledgeGapEngine(imported_repository).analyze_cohort(list(COHORT))
    gaps = [gap for report in cohort.reports for gap in report.gaps]
    assert gaps, "the imported evidence should produce at least one gap"
    assert len({gap.gap_id for gap in gaps}) == len(gaps), "gap ids must be unique"
    for gap in gaps:
        assert gap.category in GAP_CATEGORIES
        assert gap.condition_curie in COHORT
        assert gap.claim_ids or gap.evidence_ids, "every gap names its origin"


def test_each_report_condition_is_in_the_cohort(
    imported_repository: BiomedicalRepository,
) -> None:
    cohort = KnowledgeGapEngine(imported_repository).analyze_cohort(list(COHORT))
    assert {report.condition_curie for report in cohort.reports} == set(COHORT)
    statuses = {report.condition_curie: report.status for report in cohort.reports}
    assert statuses["MONDO:0007915"] == "analyzed"
    assert statuses["MONDO:0008383"] == "analyzed"
    # T1D has no imported claim: its only GWAS fixture row was intergenic and
    # was skipped, and the engine reports that honestly instead of inventing gaps.
    assert statuses["MONDO:0005147"] == "no_claims"


def test_unknown_condition_is_an_honest_empty_report(
    imported_repository: BiomedicalRepository,
) -> None:
    report = KnowledgeGapEngine(imported_repository).analyze_condition("MONDO:9999999")
    assert report.status == "no_claims"
    assert report.total_gaps == 0
