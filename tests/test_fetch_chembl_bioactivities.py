"""Unit tests for scripts/fetch_chembl_bioactivities.py (no network access)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.fetch_chembl_bioactivities import (
    collect_gene_symbols,
    fetch_bioactivities,
    load_disease_gene_symbols,
    main,
    to_adapter_records,
    validate_bundle,
)

pytestmark = pytest.mark.unit

TARGET = {"target_chembl_id": "CHEMBL2971", "pref_name": "Tyrosine-protein kinase JAK2"}
ACTIVITIES = [
    {
        "activity_id": 101,
        "target_chembl_id": "CHEMBL2971",
        "molecule_chembl_id": "CHEMBL1201585",
        "molecule_pref_name": "TOFACITINIB",
        "activity_type": "IC50",
        "value": "1.6",
        "units": "nM",
    }
]


class FakeClient:
    """Deterministic stand-in for ChEMBLClient."""

    def __init__(
        self,
        targets: dict[str, dict | None] | None = None,
        activities: dict[str, list[dict]] | None = None,
    ) -> None:
        self.targets = targets or {}
        self.activities = activities or {}
        self.search_calls: list[str] = []
        self.activity_calls: list[tuple[str, str, int]] = []

    def search_target(self, query_term: str) -> dict | None:
        self.search_calls.append(query_term)
        return self.targets.get(query_term)

    def get_target_bioactivities(
        self, target_chembl_id: str, activity_type: str = "IC50", limit: int = 15
    ) -> list[dict]:
        self.activity_calls.append((target_chembl_id, activity_type, limit))
        return list(self.activities.get(target_chembl_id, []))


class ExplodingClient:
    """Fails the test if the network path is taken."""

    def search_target(self, query_term: str) -> dict | None:
        raise AssertionError(f"unexpected target lookup for {query_term}")

    def get_target_bioactivities(self, *args: object, **kwargs: object) -> list[dict]:
        raise AssertionError("unexpected activity lookup")


def _write_genes(root: Path, slug: str, symbols: list[str]) -> None:
    data_dir = root / slug / "data"
    data_dir.mkdir(parents=True)
    payload = {"genes": [{"id": symbol} for symbol in symbols]}
    (data_dir / "genes.json").write_text(json.dumps(payload), encoding="utf-8")


# Gene loading ---------------------------------------------------------------


def test_collect_gene_symbols_deduplicates_across_modules(tmp_path: Path) -> None:
    _write_genes(tmp_path, "sle", ["IRF5", "STAT4"])
    _write_genes(tmp_path, "ra", ["STAT4", "PTPN22"])

    assert collect_gene_symbols(("sle", "ra"), diseases_root=tmp_path) == [
        "IRF5",
        "PTPN22",
        "STAT4",
    ]


def test_load_disease_gene_symbols_missing_module_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="genes.json"):
        load_disease_gene_symbols("sle", diseases_root=tmp_path)


# Conversion -----------------------------------------------------------------


def test_to_adapter_records_maps_client_fields() -> None:
    records = to_adapter_records(ACTIVITIES, target_chembl_id="CHEMBL2971", target_name="JAK2")

    assert records == [
        {
            "activity_id": "101",
            "molecule_chembl_id": "CHEMBL1201585",
            "molecule_name": "TOFACITINIB",
            "target_chembl_id": "CHEMBL2971",
            "target_name": "JAK2",
            "standard_type": "IC50",
            "value": 1.6,
        }
    ]


def test_to_adapter_records_synthesizes_activity_id() -> None:
    records = to_adapter_records(
        [{"molecule_chembl_id": "CHEMBL1", "value": "3"}],
        target_chembl_id="CHEMBL2",
        target_name="TARGET",
    )

    assert records[0]["activity_id"] == "CHEMBL2:CHEMBL1:0"


def test_to_adapter_records_skips_rows_without_molecule_or_value() -> None:
    records = to_adapter_records(
        [
            {"value": 5},
            {"molecule_chembl_id": "CHEMBL1"},
            {"molecule_chembl_id": "CHEMBL2", "value": 7},
        ],
        target_chembl_id="CHEMBL2",
        target_name="TARGET",
    )

    assert [record["molecule_chembl_id"] for record in records] == ["CHEMBL2"]


# Fetching -------------------------------------------------------------------


def test_fetch_bioactivities_caches_responses(tmp_path: Path) -> None:
    client = FakeClient({"JAK2": TARGET}, {"CHEMBL2971": ACTIVITIES})

    records, stats = fetch_bioactivities(
        client=client,
        genes=["JAK2"],
        limit=5,
        cache_dir=tmp_path,
        rate_limit=0,
        sleep=lambda _: None,
    )

    assert stats.targets_resolved == 1
    assert stats.activities == 1
    assert stats.adapter_records == 1
    assert records[0]["activity_id"] == "101"
    assert (tmp_path / "targets" / "JAK2.json").is_file()
    assert (tmp_path / "activities" / "CHEMBL2971_IC50_limit5.json").is_file()

    cached_records, cached_stats = fetch_bioactivities(
        client=ExplodingClient(),
        genes=["JAK2"],
        limit=5,
        cache_dir=tmp_path,
        rate_limit=0,
        sleep=lambda _: None,
    )

    assert cached_records == records
    assert cached_stats.targets_resolved == 1


def test_fetch_bioactivities_retries_transient_target_lookup(tmp_path: Path) -> None:
    class FlakyClient:
        def __init__(self) -> None:
            self.calls = 0

        def search_target(self, query_term: str) -> dict | None:
            self.calls += 1
            return None if self.calls == 1 else TARGET

        def get_target_bioactivities(
            self, target_chembl_id: str, activity_type: str = "IC50", limit: int = 15
        ) -> list[dict]:
            return []

    sleeps: list[float] = []
    _, stats = fetch_bioactivities(
        client=FlakyClient(),
        genes=["JAK2"],
        limit=5,
        cache_dir=tmp_path,
        rate_limit=0,
        retries=3,
        backoff=0.5,
        sleep=sleeps.append,
    )

    assert stats.targets_resolved == 1
    assert sleeps == [0.5]


def test_fetch_bioactivities_offline_uses_cache_only(tmp_path: Path) -> None:
    client = FakeClient({"JAK2": TARGET}, {"CHEMBL2971": ACTIVITIES})
    fetch_bioactivities(
        client=client,
        genes=["JAK2"],
        limit=5,
        cache_dir=tmp_path,
        rate_limit=0,
        sleep=lambda _: None,
    )

    records, stats = fetch_bioactivities(
        client=ExplodingClient(),
        genes=["JAK2"],
        limit=5,
        cache_dir=tmp_path,
        offline=True,
        rate_limit=0,
        sleep=lambda _: None,
    )

    assert stats.targets_resolved == 1
    assert len(records) == 1


def test_fetch_bioactivities_reports_unresolved_targets(tmp_path: Path) -> None:
    client = FakeClient({}, {})

    records, stats = fetch_bioactivities(
        client=client,
        genes=["JAK2", "IRF5"],
        limit=5,
        cache_dir=tmp_path,
        rate_limit=0,
        retries=1,
        sleep=lambda _: None,
    )

    assert records == []
    assert stats.targets_resolved == 0
    assert stats.target_lookups_failed == 2


def test_main_reports_unreachable_api(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    exit_code = main(
        [
            "--cache-dir",
            str(tmp_path),
            "--rate-limit",
            "0",
            "--retries",
            "1",
            "--skip-validate",
        ],
        client=FakeClient(),
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "unreachable" in (captured.out + captured.err).lower()


# Validation -----------------------------------------------------------------


def _write_artifact(path: Path) -> Path:
    path.write_text(json.dumps(ACTIVITIES), encoding="utf-8")
    return path


def test_validate_bundle_imports_into_temporary_store(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path / "chembl_activities.json")

    report = validate_bundle(artifact, version="test")

    assert report.resource_name == "chembl"
    assert report.counts.entities == 2
    assert report.counts.claims == 1
    assert report.counts.evidence == 1


def test_chembl_adapter_normalizes_target_chembl_id(tmp_path: Path) -> None:
    from med_research.biomed.imports.chembl_adapter import ChEMBLImportAdapter
    from med_research.biomed.models import ResourcePolicy

    artifact = _write_artifact(tmp_path / "chembl_activities.json")
    bundle = ChEMBLImportAdapter().parse(
        artifact, ResourcePolicy(resource_name="chembl"), version="test"
    )

    curies = {entity.primary_curie for entity in bundle.entities}
    assert "CHEMBL:CHEMBL2971" in curies
    assert "UNIPROT:CHEMBL2971" not in curies


# Client passthrough ---------------------------------------------------------


def test_chembl_client_keeps_activity_and_target_ids() -> None:
    from med_research.pipeline.external.chembl_uniprot import ChEMBLClient

    mock_response = {
        "activities": [
            {
                "activity_id": 101,
                "target_chembl_id": "CHEMBL2971",
                "molecule_chembl_id": "CHEMBL1201585",
                "molecule_pref_name": "TOFACITINIB",
                "standard_type": "IC50",
                "standard_value": "1.6",
                "standard_units": "nM",
                "standard_relation": "=",
                "pchembl_value": "8.8",
            }
        ]
    }
    with patch(
        "med_research.pipeline.external.chembl_uniprot.fetch_json", return_value=mock_response
    ):
        results = ChEMBLClient().get_target_bioactivities("CHEMBL2971", limit=1)

    assert results[0]["activity_id"] == 101
    assert results[0]["target_chembl_id"] == "CHEMBL2971"
    assert results[0]["value"] == "1.6"
