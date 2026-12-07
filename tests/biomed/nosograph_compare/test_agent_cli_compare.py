"""CLI coverage for the NosoGraph Compare V2 developer workflow.

Exercises ``nosograph compare run/show/history`` through the real argparse
tree and the fixture-backed biomedical repository (see ``conftest.py``).
"""

from __future__ import annotations

import json
import logging
from uuid import UUID, uuid4

import pytest

from med_research.biomed.identifiers import entity_uuid
from med_research.biomed.models import Entity, EntityType, ResearchRunCreate
from tests.cli_helpers import cli_help_output, parse_cli_args

CONDITIONS = ("MONDO:0000001", "MONDO:0000002", "MONDO:0000003")


def _db(compare_v2_repository) -> str:
    return str(compare_v2_repository.database.path)


def _invoke(*argv: str) -> int:
    from med_research.cli import cmd_compare

    return cmd_compare(parse_cli_args("compare", *argv))


def _add_empty_conditions(compare_v2_repository, *curies: str) -> None:
    snapshot_id = compare_v2_repository.list_active_snapshots()[0].id
    for curie in curies:
        compare_v2_repository.upsert_entity(
            Entity(
                id=entity_uuid(EntityType.CONDITION, curie),
                primary_curie=curie,
                entity_type=EntityType.CONDITION,
                created_in_snapshot_id=snapshot_id,
            )
        )


def test_compare_help_lists_the_workflow_subcommands() -> None:
    top = cli_help_output("compare", "--help")
    assert "run" in top and "show" in top and "history" in top

    run = cli_help_output("compare", "run", "--help")
    for flag in ("--dimension", "--format", "--output", "--save", "--require-comparable"):
        assert flag in run

    history = cli_help_output("compare", "history", "--help")
    assert "--limit" in history and "--offset" in history and "--json" in history


def test_compare_run_preview_summary_does_not_persist(compare_v2_repository, capsys) -> None:
    before = compare_v2_repository.list_research_runs(limit=1).total

    code = _invoke("run", *CONDITIONS[:2], "--db", _db(compare_v2_repository))

    captured = capsys.readouterr()
    assert code == 0
    assert "NosoGraph Compare V2" in captured.out
    assert "preview" in captured.out
    assert "Status: comparable" in captured.out
    assert CONDITIONS[0] in captured.out
    assert "phenotype:" in captured.out
    assert "Claim-set fingerprint:" in captured.out
    assert compare_v2_repository.list_research_runs(limit=1).total == before


def test_compare_run_save_json_export_roundtrips_through_show(
    compare_v2_repository, tmp_path, capsys
) -> None:
    export_path = tmp_path / "nested" / "comparison.json"

    code = _invoke(
        "run",
        *CONDITIONS,
        "--save",
        "--format",
        "json",
        "--output",
        str(export_path),
        "--db",
        _db(compare_v2_repository),
    )

    assert code == 0
    assert export_path.is_file()
    exported = json.loads(export_path.read_text(encoding="utf-8"))
    run_id = exported["run_id"]
    assert UUID(run_id)
    assert exported["status"] == "comparable"
    assert exported["condition_curies"] == list(CONDITIONS)
    assert exported["dimension_results"]
    assert compare_v2_repository.get_research_run(UUID(run_id)) is not None
    raw = export_path.read_bytes()
    assert raw.endswith(b"\n") and not raw.endswith(b"\n\n")

    capsys.readouterr()
    code = _invoke("show", run_id, "--format", "json", "--db", _db(compare_v2_repository))
    shown = capsys.readouterr().out

    assert code == 0
    assert shown.encode("utf-8") == raw


def test_compare_run_markdown_and_summary_exports(compare_v2_repository, tmp_path, capsys) -> None:
    code = _invoke(
        "run", *CONDITIONS[:2], "--format", "markdown", "--db", _db(compare_v2_repository)
    )
    markdown = capsys.readouterr().out
    assert code == 0
    assert markdown.startswith("# NosoGraph comparison\n")
    assert "## Reproducibility" in markdown
    assert "## Research-use disclaimer" in markdown

    summary_path = tmp_path / "summary.txt"
    code = _invoke(
        "run",
        *CONDITIONS[:2],
        "--output",
        str(summary_path),
        "--db",
        _db(compare_v2_repository),
    )
    assert code == 0
    assert "NosoGraph Compare V2" in summary_path.read_text(encoding="utf-8")


def test_compare_run_rejects_invalid_conditions(compare_v2_repository, caplog) -> None:
    with caplog.at_level(logging.ERROR):
        single = _invoke("run", CONDITIONS[0], "--db", _db(compare_v2_repository))
    assert single == 1
    assert "2 to 5 unique conditions" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.ERROR):
        unresolved = _invoke(
            "run", CONDITIONS[0], "MONDO:9999999", "--db", _db(compare_v2_repository)
        )
    assert unresolved == 1
    assert "Unresolved condition CURIE" in caplog.text


def test_compare_run_parser_rejects_unknown_dimension() -> None:
    with pytest.raises(SystemExit):
        parse_cli_args("compare", "run", CONDITIONS[0], CONDITIONS[1], "--dimension", "unknown")


def test_compare_run_require_comparable_gate(compare_v2_repository, capsys) -> None:
    _add_empty_conditions(compare_v2_repository, "MONDO:0000004", "MONDO:0000005")
    db = _db(compare_v2_repository)

    assert _invoke("run", "MONDO:0000004", "MONDO:0000005", "--db", db) == 0
    assert "Status: insufficient_data" in capsys.readouterr().out

    assert _invoke("run", "MONDO:0000004", "MONDO:0000005", "--db", db, "--require-comparable") == 2


def test_compare_show_rejects_unknown_and_malformed_run_ids(compare_v2_repository, caplog) -> None:
    with caplog.at_level(logging.ERROR):
        unknown = _invoke("show", str(uuid4()), "--db", _db(compare_v2_repository))
    assert unknown == 1
    assert "not found" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.ERROR):
        malformed = _invoke("show", "not-a-uuid", "--db", _db(compare_v2_repository))
    assert malformed == 1
    assert "expected a UUID" in caplog.text


def test_compare_history_filters_compare_runs_and_honors_paging(
    compare_v2_repository, capsys
) -> None:
    db = _db(compare_v2_repository)
    unrelated = compare_v2_repository.create_research_run(
        ResearchRunCreate(
            run_type="unrelated",
            algorithm_id="test",
            algorithm_version="1",
            software_version="test",
            input_query="not a compare run",
        )
    )
    assert _invoke("run", *CONDITIONS[:2], "--save", "--dimension", "phenotype", "--db", db) == 0
    assert _invoke("run", *CONDITIONS[:2], "--save", "--dimension", "gene", "--db", db) == 0
    capsys.readouterr()

    assert _invoke("history", "--db", db, "--limit", "10", "--json") == 0
    entries = json.loads(capsys.readouterr().out)
    run_ids = [entry["run_id"] for entry in entries]
    assert len(entries) == 2
    assert str(unrelated.id) not in run_ids
    assert {tuple(entry["dimensions"]) for entry in entries} == {("phenotype",), ("gene",)}
    assert [entry["created_at"] for entry in entries] == sorted(
        (entry["created_at"] for entry in entries), reverse=True
    )

    assert _invoke("history", "--db", db, "--limit", "1", "--offset", "1", "--json") == 0
    paged = json.loads(capsys.readouterr().out)
    assert paged == entries[1:2]

    assert _invoke("history", "--db", db, "--limit", "5") == 0
    text = capsys.readouterr().out
    assert text.startswith("RUN_ID\tSTATUS\tCONDITIONS\tDIMENSIONS\tCREATED_AT")
    assert all(run_id in text for run_id in run_ids)


def test_compare_history_rejects_invalid_paging(compare_v2_repository, caplog) -> None:
    with caplog.at_level(logging.ERROR):
        assert _invoke("history", "--db", _db(compare_v2_repository), "--limit", "0") == 1
    assert "--limit must be >= 1" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        assert _invoke("history", "--db", _db(compare_v2_repository), "--offset", "-1") == 1
    assert "--offset must be >= 0" in caplog.text


def test_legacy_biomed_compare_parser_is_unchanged() -> None:
    args = parse_cli_args(
        "biomed", "compare", "--left", "MONDO:0000001", "--right", "MONDO:0000002"
    )
    assert args.command == "biomed"
    assert args.biomed_action == "compare"
    assert args.left == "MONDO:0000001"
    assert args.right == "MONDO:0000002"
