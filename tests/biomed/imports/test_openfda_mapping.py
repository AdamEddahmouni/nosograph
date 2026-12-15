"""Mapping and offline end-to-end tests for scripts/fetch_openfda_records.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from med_research.biomed.openfda import DRUG_LABEL_ENDPOINT, OpenFDAClient
from med_research.biomed.repository import BiomedicalRepository
from scripts import fetch_openfda_records as fetch

FIXTURES = Path("tests/fixtures/biomed/openfda")


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _seed_mondo_db(path: Path, mappings: list[tuple[str, str]]) -> None:
    repository = BiomedicalRepository(path)
    repository.initialize()
    with repository.transaction() as connection:
        connection.execute(
            "INSERT INTO resource_snapshots (id, resource_name, version, checksum) "
            "VALUES (?, ?, ?, ?)",
            ("snapshot-mondo-test", "mondo", "test", "sha256:test"),
        )
        for index, (subject, obj) in enumerate(mappings):
            connection.execute(
                "INSERT INTO entity_mappings "
                "(id, subject_curie, object_curie, relation, snapshot_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (f"mapping-{index}", subject, obj, "exact", "snapshot-mondo-test"),
            )


def _write_registry(path: Path, diseases: list[dict[str, str]]) -> None:
    path.write_text(json.dumps({"diseases": diseases}), encoding="utf-8")


# ---------------------------------------------------------------- name index
def test_load_registry_entries_reuses_mondo_shaped_efo_id(tmp_path: Path) -> None:
    registry = tmp_path / "registry.json"
    _write_registry(
        registry,
        [
            {"name": "Gout", "mondo_id": "MONDO:0005393"},
            {"name": "Systemic Lupus Erythematosus", "efo_id": "MONDO_0007915"},
            {"name": "Unresolved", "efo_id": "EFO_0000319"},
        ],
    )
    entries, without_curie = fetch.load_registry_entries(registry)
    assert entries == [
        ("Gout", "MONDO:0005393"),
        ("Systemic Lupus Erythematosus", "MONDO:0007915"),
    ]
    assert without_curie == 1


def test_name_index_matches_normalized_phrase() -> None:
    index = fetch.DiseaseNameIndex(
        [
            ("Behçet disease", "MONDO:0007191"),
            ("Gout", "MONDO:0005393"),
        ]
    )
    matches = index.find("History of BEHCET DISEASE, not gout.")
    assert [match.curie for match in matches] == ["MONDO:0007191", "MONDO:0005393"]


def test_name_index_strips_possessives() -> None:
    index = fetch.DiseaseNameIndex([("Alzheimer disease", "MONDO:0004975")])
    assert [match.curie for match in index.find("Alzheimer's disease")] == ["MONDO:0004975"]


def test_name_index_prefers_longest_match() -> None:
    index = fetch.DiseaseNameIndex(
        [
            ("Lupus", "MONDO:0000001"),
            ("Systemic lupus erythematosus", "MONDO:0007915"),
        ]
    )
    matches = index.find("systemic lupus erythematosus")
    assert [match.curie for match in matches] == ["MONDO:0007915"]


def test_name_index_skips_ambiguous_names() -> None:
    index = fetch.DiseaseNameIndex([("Gout", "MONDO:0005393"), ("Gout", "MONDO:0000002")])
    assert index.find("gout") == []
    assert index.ambiguous_names == 1


# -------------------------------------------------------------------- xrefs
def test_load_mondo_xrefs_inverts_and_drops_ambiguity(tmp_path: Path) -> None:
    db = tmp_path / "biomedical.sqlite3"
    _seed_mondo_db(
        db,
        [
            ("MONDO:0007915", "UMLS:C0024141"),
            ("MONDO:0007915", "OMIM:152700"),
            ("MONDO:0000002", "OMIM:152700"),
            ("MONDO:0000003", "DOID:9074"),
        ],
    )
    xrefs, ambiguous = fetch.load_mondo_xrefs(db)
    assert xrefs == {"UMLS:C0024141": "MONDO:0007915"}
    assert ambiguous == 1


def test_mapper_prefers_xref_over_name() -> None:
    mapper = fetch.ConditionMapper(
        name_index=fetch.DiseaseNameIndex([("Gout", "MONDO:0005393")]),
        xrefs={"OMIM:152700": "MONDO:0007915"},
    )
    matches = mapper.map_text("Gout associated with OMIM:152700")
    assert [(match.curie, match.method) for match in matches] == [
        ("MONDO:0007915", "xref"),
        ("MONDO:0005393", "name"),
    ]


def test_xref_match_uses_registry_label_when_known() -> None:
    mapper = fetch.ConditionMapper(
        name_index=fetch.DiseaseNameIndex([("Systemic lupus erythematosus", "MONDO:0007915")]),
        xrefs={"OMIM:152700": "MONDO:0007915"},
    )
    matches = mapper.map_text("OMIM:152700")
    assert [(match.curie, match.label, match.method) for match in matches] == [
        ("MONDO:0007915", "Systemic lupus erythematosus", "xref")
    ]


def test_mapper_returns_nothing_for_unknown_text() -> None:
    mapper = fetch.ConditionMapper(
        name_index=fetch.DiseaseNameIndex([("Gout", "MONDO:0005393")]),
        xrefs={},
    )
    assert mapper.map_text("an entirely unlisted syndrome") == []


# ------------------------------------------------------------ record mapping
def test_map_label_records_emits_adapter_shape(tmp_path: Path) -> None:
    db = tmp_path / "biomedical.sqlite3"
    _seed_mondo_db(db, [("MONDO:0007915", "OMIM:152700")])
    registry = tmp_path / "registry.json"
    _write_registry(
        registry,
        [
            {"name": "Systemic lupus erythematosus", "mondo_id": "MONDO:0007915"},
            {"name": "Gout", "mondo_id": "MONDO:0005393"},
        ],
    )
    mapper = fetch.ConditionMapper.from_paths(registry, db)
    normalized = [fetch.parse_label_record(item) for item in _load("label_search.json")["results"]]
    result = fetch.map_label_records(normalized, mapper)

    assert result.stats.fetched == 4
    assert result.stats.emitted == 3
    assert result.stats.skipped_unmapped == 1
    assert result.stats.mapped_by_name == 2
    assert result.stats.mapped_by_xref == 1
    for record in result.records:
        assert record["condition_curie"].startswith("MONDO:")
        assert record["record_type"] == "indication"
        assert "drug_name" in record and "report_id" in record


def test_map_label_records_never_invents_curie() -> None:
    mapper = fetch.ConditionMapper(name_index=fetch.DiseaseNameIndex([]), xrefs={})
    normalized = [fetch.parse_label_record(item) for item in _load("label_search.json")["results"]]
    result = fetch.map_label_records(normalized, mapper)
    assert result.records == []
    assert result.stats.skipped_unmapped == 4


def test_map_event_records_uses_reaction_terms() -> None:
    mapper = fetch.ConditionMapper(
        name_index=fetch.DiseaseNameIndex(
            [
                ("Systemic lupus erythematosus", "MONDO:0007915"),
                ("Gout", "MONDO:0005393"),
            ]
        ),
        xrefs={},
    )
    normalized = [fetch.parse_event_record(item) for item in _load("event_search.json")["results"]]
    result = fetch.map_event_records(normalized, mapper)
    assert result.stats.fetched == 2
    assert result.stats.emitted == 2
    assert {record["condition_curie"] for record in result.records} == {
        "MONDO:0007915",
        "MONDO:0005393",
    }
    assert all(record["record_type"] == "adverse_event" for record in result.records)


# --------------------------------------------------------------- validation
def test_validate_records_imports_into_temporary_store() -> None:
    records = [
        {
            "drug_name": "HYDROXYCHLOROQUINE",
            "pubchem_cid": 3652,
            "condition_curie": "MONDO:0007915",
            "condition_name": "Systemic Lupus Erythematosus",
            "report_id": "FDA10001",
            "record_type": "indication",
        },
        {
            "drug_name": "HYDROXYCHLOROQUINE",
            "pubchem_cid": 3652,
            "condition_curie": "MONDO:0005359",
            "condition_name": "Retinopathy",
            "report_id": "FDA10002",
            "record_type": "adverse_event",
        },
    ]
    validation = fetch.validate_records(records)
    assert validation["counts"]["claims"] == 2
    assert validation["counts"]["evidence"] == 2
    assert validation["counts"]["entities"] >= 3
    assert validation["warnings"] == 0


# ------------------------------------------------------------- offline main
def test_main_offline_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = _load("label_search.json")
    cache = tmp_path / "cache"
    seed_session = type(
        "Session",
        (),
        {
            "get": lambda self, url, params=None, timeout=None: type(
                "Response",
                (),
                {
                    "status_code": 200,
                    "headers": {},
                    "text": "",
                    "json": lambda self: payload,
                },
            )()
        },
    )()
    client = OpenFDAClient(cache_dir=cache, session=seed_session)  # type: ignore[arg-type]
    client.search(
        DRUG_LABEL_ENDPOINT,
        search=fetch.DEFAULT_SEARCH["label"],
        limit=3,
        skip=0,
    )

    db = tmp_path / "biomedical.sqlite3"
    _seed_mondo_db(db, [("MONDO:0007915", "OMIM:152700")])
    registry = tmp_path / "registry.json"
    _write_registry(
        registry,
        [
            {"name": "Systemic lupus erythematosus", "mondo_id": "MONDO:0007915"},
            {"name": "Gout", "mondo_id": "MONDO:0005393"},
        ],
    )
    output = tmp_path / "records.json"

    exit_code = fetch.main(
        [
            "--offline",
            "--cache-dir",
            str(cache),
            "--limit",
            "3",
            "--page-size",
            "3",
            "--registry",
            str(registry),
            "--db",
            str(db),
            "--output",
            str(output),
            "--validate",
        ]
    )
    assert exit_code == 0
    emitted = json.loads(output.read_text(encoding="utf-8"))
    assert emitted["metadata"]["mapping"]["emitted"] == 3
    assert {record["condition_curie"] for record in emitted["results"]} == {
        "MONDO:0007915",
        "MONDO:0005393",
    }
    captured = capsys.readouterr()
    assert "validated in temporary store" in captured.out
