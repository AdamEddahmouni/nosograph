"""Self-tests for ``scripts/audit_import_graph.py``.

The auditor is the ratchet that keeps the internal dependency graph acyclic
and layered, so it is itself tested against small synthetic packages: a clean
tree must pass, and each failure mode the audit exists to catch (runtime
cycle, lazy/typing imports, layering violation, baseline drift) must be
reported with the expected exit code.

``main()`` is invoked in-process with ``capsys`` so the tests stay fast while
still exercising the CLI contract (arguments, exit codes, printed reports).
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.audit_import_graph import (
    LAZY,
    RUNTIME,
    TYPING,
    build_graph,
    main,
    representative_cycle,
    strongly_connected_components,
)


def build_pkg(root: Path, files: dict[str, str]) -> Path:
    """Create a ``src/med_research`` package under *root* and return its path."""
    package = root / "src" / "med_research"
    for relative, content in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return package


CYCLE_FILES = {
    "__init__.py": "",
    "a.py": "from med_research import b\n",
    "b.py": "from med_research import a\n",
}


def test_clean_graph_passes(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": "from med_research import b\n",
            "b.py": "def run():\n    return 1\n",
        },
    )
    assert main(["--root", str(root), "--no-baseline"]) == 0
    assert "OK: no new import-graph findings" in capsys.readouterr().out


def test_runtime_cycle_fails(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, CYCLE_FILES)
    assert main(["--root", str(root), "--no-baseline"]) == 1
    out = capsys.readouterr().out
    assert "FAIL cycle" in out
    assert "med_research.a" in out
    assert "med_research.b" in out


def test_lazy_import_is_not_an_import_time_cycle(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": "def load():\n    from med_research import b\n    return b\n",
            "b.py": "from med_research import a\n",
        },
    )
    # Default: only runtime edges, so b -> a is acyclic.
    assert main(["--root", str(root), "--no-baseline"]) == 0
    capsys.readouterr()
    # Widening the graph exposes the logical cycle.
    assert main(["--root", str(root), "--no-baseline", "--include-lazy"]) == 1
    assert "FAIL cycle" in capsys.readouterr().out


def test_type_checking_import_is_excluded_by_default(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": (
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from med_research import b\n"
            ),
            "b.py": "from med_research import a\n",
        },
    )
    assert main(["--root", str(root), "--no-baseline"]) == 0
    capsys.readouterr()
    assert main(["--root", str(root), "--no-baseline", "--include-typing"]) == 1
    assert "FAIL cycle" in capsys.readouterr().out


def test_import_kinds_are_classified(tmp_path: Path) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": (
                "from typing import TYPE_CHECKING\n"
                "from med_research import runtime_target\n"
                "if TYPE_CHECKING:\n"
                "    from med_research import typing_target\n"
                "def load():\n"
                "    from med_research import lazy_target\n"
            ),
            "runtime_target.py": "",
            "typing_target.py": "",
            "lazy_target.py": "",
        },
    )
    graph = build_graph(root)
    kinds = {
        edge.target: edge.kinds for edge in graph.edges.values() if edge.source == "med_research.a"
    }
    assert kinds["med_research.runtime_target"] == {RUNTIME}
    assert kinds["med_research.typing_target"] == {TYPING}
    assert kinds["med_research.lazy_target"] == {LAZY}


def test_relative_imports_resolve(tmp_path: Path) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "other.py": "",
            "pkg/__init__.py": "from . import sibling\n",
            "pkg/sibling.py": "from .. import other\n",
        },
    )
    graph = build_graph(root)
    assert ("med_research.pkg", "med_research.pkg.sibling") in graph.edges
    assert ("med_research.pkg.sibling", "med_research.other") in graph.edges


def test_from_package_import_submodule_adds_both_edges(tmp_path: Path) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "pkg/__init__.py": "",
            "pkg/sub.py": "",
            "user.py": "from med_research.pkg import sub\n",
        },
    )
    graph = build_graph(root)
    assert ("med_research.user", "med_research.pkg") in graph.edges
    assert ("med_research.user", "med_research.pkg.sub") in graph.edges


def test_external_imports_are_ignored(tmp_path: Path) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": "import os\nfrom pathlib import Path\nimport med_research\n",
        },
    )
    graph = build_graph(root)
    targets = {target for source, target in graph.edges if source == "med_research.a"}
    assert targets == {"med_research"}


def test_layering_violation_fails(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "biomed/__init__.py": "",
            "biomed/core.py": "from med_research.web import api\n",
            "web/__init__.py": "",
            "web/api.py": "",
        },
    )
    assert main(["--root", str(root), "--no-baseline"]) == 1
    out = capsys.readouterr().out
    assert "[domain-no-web]" in out
    assert "med_research.biomed.core -> med_research.web.api" in out


def test_baseline_ratchets_known_findings(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, CYCLE_FILES)
    baseline = tmp_path / "baseline.json"
    assert main(["--root", str(root), "--baseline", str(baseline), "--update-baseline"]) == 0
    assert baseline.exists()
    capsys.readouterr()

    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["cycles"] == [{"members": ["med_research.a", "med_research.b"]}]

    # The accepted cycle no longer fails the check.
    assert main(["--root", str(root), "--baseline", str(baseline)]) == 0
    assert "OK: no new import-graph findings" in capsys.readouterr().out

    # A second, unrelated cycle is a new finding.
    (root / "c.py").write_text("from med_research import d\n", encoding="utf-8")
    (root / "d.py").write_text("from med_research import c\n", encoding="utf-8")
    assert main(["--root", str(root), "--baseline", str(baseline)]) == 1
    out = capsys.readouterr().out
    assert "new cycle" in out
    assert "med_research.c" in out


def test_stale_baseline_entries_are_reported(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, {"__init__.py": "", "a.py": ""})
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "version": 1,
                "cycles": [{"members": ["med_research.gone", "med_research.also_gone"]}],
                "violations": [],
            }
        ),
        encoding="utf-8",
    )
    assert main(["--root", str(root), "--baseline", str(baseline)]) == 0
    assert "no longer found" in capsys.readouterr().out


def test_mermaid_and_dot_render(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "a.py": "from med_research import b\n",
            "b.py": "",
        },
    )
    assert main(["--root", str(root), "--format", "mermaid", "--collapse", "0"]) == 0
    mermaid = capsys.readouterr().out
    assert mermaid.startswith("flowchart LR")
    assert '["med_research.a"]' in mermaid
    assert "--> " in mermaid

    assert main(["--root", str(root), "--format", "dot", "--collapse", "0"]) == 0
    dot = capsys.readouterr().out
    assert dot.startswith("digraph imports {")
    assert '"med_research.a" -> "med_research.b";' in dot


def test_mermaid_collapses_and_aggregates(tmp_path: Path, capsys) -> None:
    root = build_pkg(
        tmp_path,
        {
            "__init__.py": "",
            "pkg/__init__.py": "",
            "pkg/one.py": "from med_research.other import first\n",
            "pkg/two.py": "from med_research.other import second\n",
            "other/__init__.py": "",
            "other/first.py": "",
            "other/second.py": "",
        },
    )
    assert main(["--root", str(root), "--format", "mermaid", "--collapse", "2"]) == 0
    mermaid = capsys.readouterr().out
    assert '"med_research.pkg"' in mermaid
    assert '"med_research.other"' in mermaid
    # Each ``from pkg import name`` yields the package edge plus the submodule
    # edge, so two importers aggregate to four collapsed edges.
    assert "-->|4|" in mermaid


def test_json_report_schema(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, CYCLE_FILES)
    assert main(["--root", str(root), "--no-baseline", "--format", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["modules"] == 3
    assert report["new_cycles"] == 1
    assert report["cycles"][0]["members"] == ["med_research.a", "med_research.b"]
    assert report["cycles"][0]["path"][0] == "med_research.a"
    assert report["cycles"][0]["baselined"] is False
    # a -> b and b -> a, each also importing the package __init__.
    assert report["edge_kinds"] == {"runtime": 4, "lazy": 0, "typing": 0}
    assert set(report["metrics"]) == {"top_fan_in", "top_fan_out"}


def test_metrics_report(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, CYCLE_FILES)
    assert main(["--root", str(root), "--no-baseline", "--metrics"]) == 1
    out = capsys.readouterr().out
    assert "Coupling (fan-in" in out
    assert "Coupling (fan-out" in out


def test_bad_root_exits_2(tmp_path: Path, capsys) -> None:
    assert main(["--root", str(tmp_path / "missing"), "--no-baseline"]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_invalid_baseline_exits_2(tmp_path: Path, capsys) -> None:
    root = build_pkg(tmp_path, {"__init__.py": ""})
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"version": 999}', encoding="utf-8")
    assert main(["--root", str(root), "--baseline", str(baseline)]) == 2
    assert "cannot read baseline" in capsys.readouterr().err


def test_scc_and_representative_cycle() -> None:
    graph = {
        "med_research.a": {"med_research.b"},
        "med_research.b": {"med_research.c"},
        "med_research.c": {"med_research.a"},
        "med_research.leaf": {"med_research.a"},
    }
    components = strongly_connected_components(graph)
    assert components == [("med_research.a", "med_research.b", "med_research.c")]
    path = representative_cycle(components[0], graph)
    assert path[0] == path[-1] == "med_research.a"
    assert set(path) == {"med_research.a", "med_research.b", "med_research.c"}
