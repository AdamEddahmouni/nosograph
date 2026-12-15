"""Tests for OpenTargetsBulkStore (offline fixture parquet)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from med_research.diseases.bulk_store import OpenTargetsBulkStore, manifest_path, normalize_efo

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "opentargets"
FIXTURE_VERSION = FIXTURES / "25.03"


@pytest.fixture(scope="module")
def fixture_bulk_root(tmp_path_factory) -> Path:
    """Copy fixture parquet + manifest into an isolated temp bulk root."""
    tmp = tmp_path_factory.mktemp("bulk")
    bulk_root = tmp / "opentargets"
    version_dir = bulk_root / "25.03"
    import shutil

    if not FIXTURE_VERSION.is_dir():
        from tests.fixtures.opentargets.build_fixtures import main as build

        build()
    shutil.copytree(FIXTURE_VERSION, version_dir)
    manifest = {
        "version": "25.03",
        "source": "test_fixtures",
        "tables": ["disease", "association_overall_direct", "known_drug", "disease_phenotype"],
        "path": str(version_dir),
    }
    manifest_path(bulk_root).parent.mkdir(parents=True, exist_ok=True)
    manifest_path(bulk_root).write_text(json.dumps(manifest), encoding="utf-8")
    return bulk_root


@pytest.fixture
def store(fixture_bulk_root: Path) -> OpenTargetsBulkStore:
    return OpenTargetsBulkStore(bulk_root=fixture_bulk_root, version="25.03")


def test_is_available(store: OpenTargetsBulkStore) -> None:
    assert store.is_available()


def test_resolve_disease_by_name(store: OpenTargetsBulkStore) -> None:
    resolved = store.resolve_disease("Rheumatoid Arthritis")
    assert resolved is not None
    assert resolved.efo_id == "EFO_0001370"
    assert "Arthritis" in resolved.name


def test_get_targets(store: OpenTargetsBulkStore) -> None:
    targets = store.get_targets("EFO_0001370", limit=10)
    symbols = {t["symbol"] for t in targets}
    assert "TNF" in symbols
    assert "JAK2" in symbols
    assert all(t["score"] is not None for t in targets)


def test_get_drugs(store: OpenTargetsBulkStore) -> None:
    drugs = store.get_drugs("EFO_0001370", limit=10)
    names = {d["name"] for d in drugs}
    assert "Adalimumab" in names


def test_get_phenotypes(store: OpenTargetsBulkStore) -> None:
    phenotypes = store.get_phenotypes("EFO_0001370")
    assert "Arthritis" in phenotypes


def test_normalize_efo() -> None:
    assert normalize_efo("EFO:0001370") == "EFO_0001370"
    assert normalize_efo("EFO_0001370") == "EFO_0001370"


def test_count_drugs_normalizes_the_disease_id(store: OpenTargetsBulkStore) -> None:
    assert store.count_drugs("EFO:0001370") == store.count_drugs("EFO_0001370") > 0


@pytest.fixture(scope="module")
def indications_bulk_root(tmp_path_factory) -> Path:
    """A 26.12-shaped bulk root: clinical_indication instead of known_drug."""
    import duckdb

    tmp = tmp_path_factory.mktemp("bulk2612")
    bulk_root = tmp / "opentargets"
    version_dir = bulk_root / "26.12"

    def write(table: str, sql: str) -> None:
        directory = version_dir / table
        directory.mkdir(parents=True)
        target = str(directory / "part-0.parquet").replace("\\", "/")
        duckdb.connect().execute(f"COPY ({sql}) TO '{target}' (FORMAT PARQUET)")

    write(
        "clinical_indication",
        "select 'EFO_0001370' as diseaseId, 'CHEMBL1' as drugId, 'APPROVAL' as maxClinicalStage",
    )
    write(
        "drug_molecule",
        "select 'CHEMBL1' as id, 'Adalimumab' as name, 'Antibody' as drugType",
    )
    write(
        "drug_mechanism_of_action",
        "select ['CHEMBL1'] as chemblIds, 'TNF inhibitor' as mechanismOfAction, "
        "['ENSG000001'] as targets",
    )
    write(
        "target",
        "select 'ENSG000001' as id, 'TNF' as approvedSymbol, "
        "'Tumor necrosis factor' as approvedName, 'protein_coding' as biotype",
    )
    write("disease", "select 'EFO_0001370' as id, 'Rheumatoid arthritis' as name")
    write(
        "association_overall_direct",
        "select 'EFO_0001370' as diseaseId, 'ENSG000001' as targetId, "
        "CAST(0.8 AS DOUBLE) as associationScore",
    )
    manifest = {
        "version": "26.12",
        "source": "test_fixtures",
        "tables": [
            "disease",
            "target",
            "association_overall_direct",
            "clinical_indication",
            "drug_molecule",
            "drug_mechanism_of_action",
        ],
        "path": str(version_dir),
    }
    manifest_path(bulk_root).parent.mkdir(parents=True, exist_ok=True)
    manifest_path(bulk_root).write_text(json.dumps(manifest), encoding="utf-8")
    return bulk_root


@pytest.fixture
def indications_store(indications_bulk_root: Path) -> OpenTargetsBulkStore:
    return OpenTargetsBulkStore(bulk_root=indications_bulk_root, version="26.12")


def test_indications_schema_is_available(indications_store: OpenTargetsBulkStore) -> None:
    assert indications_store.is_available()


def test_indications_schema_returns_drugs(indications_store: OpenTargetsBulkStore) -> None:
    drugs = indications_store.get_drugs("EFO:0001370", limit=5)
    assert [drug["name"] for drug in drugs] == ["Adalimumab"]
    assert drugs[0]["targets"] == ["TNF"]
    assert drugs[0]["mechanism"] == "TNF inhibitor"
    assert drugs[0]["phase"] == "APPROVAL"


def test_indications_schema_counts_drugs(indications_store: OpenTargetsBulkStore) -> None:
    assert indications_store.count_drugs("EFO:0001370") == 1


def test_indications_schema_returns_targets(indications_store: OpenTargetsBulkStore) -> None:
    targets = indications_store.get_targets("EFO:0001370")
    assert targets == [{"symbol": "TNF", "name": "Tumor necrosis factor", "score": 0.8}]
