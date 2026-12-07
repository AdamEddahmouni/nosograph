#!/usr/bin/env python3
"""Internal import-graph auditor for the med_research package.

Complements ``scripts/check_imports.py``: that script checks that every
internal import *resolves*; this one checks the *shape* of the resulting
dependency graph:

* import-time cycles (strongly connected components over runtime imports),
* layering violations (for example the biomedical domain importing the web
  layer), and
* coupling metrics plus a renderable architecture diagram (Mermaid or DOT).

The audit is pure AST: nothing is imported or executed, so it is fast, has no
side effects, and does not require the package to be installed.

Imports are classified by where they execute:

``runtime``
    Module level, executed at import time.
``lazy``
    Inside a function or method body, executed on call.
``typing``
    Under ``if TYPE_CHECKING:``, never executed at runtime.

Cycle detection uses runtime imports only by default, because lazy and typing
imports cannot create an import-time cycle. ``--include-lazy`` and
``--include-typing`` widen the graph for "logical" cycle review. Layering rules
always consider runtime and lazy imports (a lazy layer violation is still a
violation) and add typing imports only with ``--include-typing``.

Usage::

    python scripts/audit_import_graph.py                       # check vs baseline
    python scripts/audit_import_graph.py --no-baseline          # strict: any finding fails
    python scripts/audit_import_graph.py --include-lazy         # logical cycles too
    python scripts/audit_import_graph.py --metrics              # coupling hotspots
    python scripts/audit_import_graph.py --format mermaid --focus med_research.web
    python scripts/audit_import_graph.py --format dot --collapse 2
    python scripts/audit_import_graph.py --update-baseline      # accept current findings

Exit codes::

    0  no findings outside the baseline (or a graph/report format was requested)
    1  new cycles or layering violations not covered by the baseline
    2  usage error (bad root, unparsable module, unreadable baseline, ...)
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys
from collections import Counter, defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass, field

PACKAGE = "med_research"
DEFAULT_ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / PACKAGE
DEFAULT_BASELINE = pathlib.Path(__file__).resolve().parent / "import_graph_baseline.json"
BASELINE_VERSION = 1

RUNTIME = "runtime"
LAZY = "lazy"
TYPING = "typing"
_KIND_RANK = {TYPING: 0, LAZY: 1, RUNTIME: 2}


@dataclass(frozen=True)
class LayerRule:
    """One "these modules must never import those modules" boundary."""

    id: str
    importer: str
    forbidden: str
    reason: str


DEFAULT_RULES: tuple[LayerRule, ...] = (
    LayerRule(
        "domain-no-web",
        "med_research.biomed",
        "med_research.web",
        "the biomedical domain must not depend on the web layer",
    ),
    LayerRule(
        "pipeline-no-web",
        "med_research.pipeline",
        "med_research.web",
        "pipeline modules must not depend on the web layer",
    ),
    LayerRule(
        "diseases-no-web",
        "med_research.diseases",
        "med_research.web",
        "the disease registry must not depend on the web layer",
    ),
    LayerRule(
        "web-no-source-adapters",
        "med_research.web",
        "med_research.biomed.imports",
        "the UI must not import biomedical source adapters directly; go through a service",
    ),
)


# ── AST import collection ────────────────────────────────────────────────────


@dataclass(frozen=True)
class RawImport:
    """One import statement, before relative/absolute resolution."""

    module: str
    names: tuple[str, ...]
    level: int
    kind: str
    lineno: int


def _is_type_checking(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "TYPE_CHECKING"
    if isinstance(node, ast.Attribute):
        return node.attr == "TYPE_CHECKING"
    return False


class _ImportCollector(ast.NodeVisitor):
    """Collect imports together with the execution context they live in."""

    def __init__(self) -> None:
        self.imports: list[RawImport] = []
        self._kind = RUNTIME

    def collect(self, tree: ast.Module) -> list[RawImport]:
        self.visit(tree)
        return self.imports

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(RawImport(alias.name, (), 0, self._kind, node.lineno))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        names = tuple(alias.name for alias in node.names if alias.name != "*")
        self.imports.append(
            RawImport(node.module or "", names, node.level, self._kind, node.lineno)
        )

    def visit_If(self, node: ast.If) -> None:
        if not _is_type_checking(node.test):
            self.generic_visit(node)
            return
        previous = self._kind
        self._kind = TYPING
        for child in node.body:
            self.visit(child)
        self._kind = previous
        for child in node.orelse:
            self.visit(child)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Decorators and default values are evaluated at definition time.
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.visit(default)
        previous = self._kind
        self._kind = LAZY
        for statement in node.body:
            self.visit(statement)
        self._kind = previous

    def visit_Lambda(self, node: ast.Lambda) -> None:
        previous = self._kind
        self._kind = LAZY
        self.generic_visit(node)
        self._kind = previous


# ── Graph construction ──────────────────────────────────────────────────────


@dataclass
class ModuleEdge:
    """A deduplicated import edge with every context it was seen in."""

    source: str
    target: str
    kinds: set[str] = field(default_factory=set)
    linenos: set[int] = field(default_factory=set)

    @property
    def kind(self) -> str:
        return max(self.kinds, key=_KIND_RANK.__getitem__)


class ImportGraph:
    """Internal module dependency graph for one package root."""

    def __init__(self, modules: dict[str, pathlib.Path]) -> None:
        self.modules = modules
        self.edges: dict[tuple[str, str], ModuleEdge] = {}

    def add(self, source: str, target: str, kind: str, lineno: int) -> None:
        if source == target:
            return
        edge = self.edges.setdefault((source, target), ModuleEdge(source, target))
        edge.kinds.add(kind)
        edge.linenos.add(lineno)

    def adjacency(self, kinds: set[str]) -> dict[str, set[str]]:
        graph: dict[str, set[str]] = defaultdict(set)
        for edge in self.edges.values():
            if edge.kinds & kinds:
                graph[edge.source].add(edge.target)
        return dict(graph)

    def kind_counts(self) -> dict[str, int]:
        counts = Counter(edge.kind for edge in self.edges.values())
        return {kind: counts.get(kind, 0) for kind in (RUNTIME, LAZY, TYPING)}


def discover_modules(root: pathlib.Path) -> dict[str, pathlib.Path]:
    """Map every ``.py`` file under *root* to its dotted module name."""
    modules: dict[str, pathlib.Path] = {}
    for path in sorted(root.rglob("*.py")):
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        modules[".".join([PACKAGE, *parts])] = path
    return modules


def _absolute_base(package: str, module: str, level: int) -> str:
    """Resolve the base of an import statement to an absolute dotted name.

    ``package`` is the package the statement lives in (the module itself for
    ``__init__.py`` files) and ``level`` is the number of leading dots.
    """
    if level == 0:
        return module
    parts = package.split(".")
    keep = len(parts) - (level - 1)
    if keep <= 0:
        return ""
    base = ".".join(parts[:keep])
    return f"{base}.{module}" if module else base


def _resolve_module(target: str, modules: dict[str, pathlib.Path]) -> str | None:
    """Return the nearest existing module for *target* (a name may be an attr)."""
    candidate = target
    while candidate:
        if candidate in modules:
            return candidate
        if "." not in candidate:
            return None
        candidate = candidate.rsplit(".", 1)[0]
    return None


def build_graph(root: pathlib.Path) -> ImportGraph:
    """Parse every module under *root* and build the internal import graph."""
    modules = discover_modules(root)
    graph = ImportGraph(modules)
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package = name if path.name == "__init__.py" else name.rsplit(".", 1)[0]
        for raw in _ImportCollector().collect(tree):
            base = _absolute_base(package, raw.module, raw.level)
            if not base.startswith(PACKAGE):
                continue
            # ``import a.b`` targets a.b; ``from a.b import c`` imports both the
            # a.b package and a.b.c when c is a submodule.
            targets = [base, *(f"{base}.{alias}" for alias in raw.names)]
            for target in targets:
                resolved = _resolve_module(target, modules)
                if resolved is not None:
                    graph.add(name, resolved, raw.kind, raw.lineno)
    return graph


# ── Analysis ────────────────────────────────────────────────────────────────


def strongly_connected_components(graph: dict[str, set[str]]) -> list[tuple[str, ...]]:
    """Iterative Tarjan; returns the sorted member tuples of every cycle."""
    nodes = set(graph) | {target for targets in graph.values() for target in targets}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[tuple[str, ...]] = []
    counter = 0

    for start in sorted(nodes):
        if start in index:
            continue
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        work: list[tuple[str, Iterator[str]]] = [(start, iter(sorted(graph.get(start, ()))))]
        while work:
            node, neighbours = work[-1]
            advanced = False
            for neighbour in neighbours:
                if neighbour not in index:
                    index[neighbour] = low[neighbour] = counter
                    counter += 1
                    stack.append(neighbour)
                    on_stack.add(neighbour)
                    work.append((neighbour, iter(sorted(graph.get(neighbour, ())))))
                    advanced = True
                    break
                if neighbour in on_stack:
                    low[node] = min(low[node], index[neighbour])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(tuple(sorted(component)))
    return sorted(components)


def representative_cycle(members: tuple[str, ...], graph: dict[str, set[str]]) -> list[str]:
    """Shortest cycle path through *members*, starting at the first member."""
    member_set = set(members)
    start = members[0]
    previous: dict[str, str] = {}
    queue: deque[str] = deque([start])
    seen = {start}
    while queue:
        node = queue.popleft()
        for neighbour in sorted(graph.get(node, ())):
            if neighbour not in member_set:
                continue
            if neighbour == start:
                path = [node]
                while path[-1] != start:
                    path.append(previous[path[-1]])
                path.reverse()
                return [*path, start]
            if neighbour not in seen:
                seen.add(neighbour)
                previous[neighbour] = node
                queue.append(neighbour)
    return [*members, members[0]]


@dataclass(frozen=True)
class Violation:
    rule: str
    importer: str
    imported: str
    kind: str
    reason: str
    lineno: int


def _under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def find_violations(
    graph: ImportGraph, rules: tuple[LayerRule, ...], kinds: set[str]
) -> list[Violation]:
    violations: list[Violation] = []
    for edge in graph.edges.values():
        effective = edge.kinds & kinds
        if not effective:
            continue
        kind = max(effective, key=_KIND_RANK.__getitem__)
        for rule in rules:
            if _under(edge.source, rule.importer) and _under(edge.target, rule.forbidden):
                violations.append(
                    Violation(
                        rule.id,
                        edge.source,
                        edge.target,
                        kind,
                        rule.reason,
                        min(edge.linenos),
                    )
                )
    return sorted(violations, key=lambda v: (v.rule, v.importer, v.imported))


def coupling_metrics(graph: ImportGraph, kinds: set[str], top: int) -> dict[str, list[dict]]:
    fan_in: Counter[str] = Counter()
    fan_out: Counter[str] = Counter()
    for edge in graph.edges.values():
        if edge.kinds & kinds:
            fan_out[edge.source] += 1
            fan_in[edge.target] += 1

    def ranked(counter: Counter[str]) -> list[dict]:
        ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
        return [{"module": module, "count": count} for module, count in ordered[:top]]

    return {"top_fan_in": ranked(fan_in), "top_fan_out": ranked(fan_out)}


# ── Baseline ────────────────────────────────────────────────────────────────


@dataclass
class Baseline:
    cycles: set[tuple[str, ...]] = field(default_factory=set)
    violations: set[tuple[str, str, str]] = field(default_factory=set)


def load_baseline(path: pathlib.Path) -> Baseline:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("version") != BASELINE_VERSION:
        raise ValueError(
            f"unsupported baseline version {payload.get('version')!r} (expected {BASELINE_VERSION})"
        )
    cycles = {tuple(entry["members"]) for entry in payload.get("cycles", [])}
    violations = {
        (entry["rule"], entry["importer"], entry["imported"])
        for entry in payload.get("violations", [])
    }
    return Baseline(cycles, violations)


def baseline_payload(cycles: set[tuple[str, ...]], violations: set[tuple[str, str, str]]) -> dict:
    return {
        "version": BASELINE_VERSION,
        "comment": (
            "Known import-graph findings accepted by scripts/audit_import_graph.py. "
            "Regenerate with --update-baseline after reviewing each entry."
        ),
        "cycles": [{"members": list(cycle)} for cycle in sorted(cycles)],
        "violations": [
            {"rule": rule, "importer": importer, "imported": imported}
            for rule, importer, imported in sorted(violations)
        ],
    }


# ── Report ──────────────────────────────────────────────────────────────────


def build_report(
    graph: ImportGraph,
    *,
    cycle_kinds: set[str],
    layer_kinds: set[str],
    rules: tuple[LayerRule, ...],
    baseline: Baseline,
    top: int,
) -> dict:
    adjacency = graph.adjacency(cycle_kinds)
    cycles = strongly_connected_components(adjacency)
    violations = find_violations(graph, rules, layer_kinds)
    cycle_keys = set(cycles)
    violation_keys = {(v.rule, v.importer, v.imported) for v in violations}
    return {
        "modules": len(graph.modules),
        "edges": len(graph.edges),
        "edge_kinds": graph.kind_counts(),
        "cycle_kinds": sorted(cycle_kinds),
        "cycles": [
            {
                "members": list(cycle),
                "path": representative_cycle(cycle, adjacency),
                "baselined": cycle in baseline.cycles,
            }
            for cycle in cycles
        ],
        "violations": [
            {
                "rule": violation.rule,
                "importer": violation.importer,
                "imported": violation.imported,
                "kind": violation.kind,
                "reason": violation.reason,
                "lineno": violation.lineno,
                "baselined": (violation.rule, violation.importer, violation.imported)
                in baseline.violations,
            }
            for violation in violations
        ],
        "new_cycles": len(cycle_keys - baseline.cycles),
        "new_violations": len(violation_keys - baseline.violations),
        "stale_baseline": {
            "cycles": [list(cycle) for cycle in sorted(baseline.cycles - cycle_keys)],
            "violations": [
                {"rule": rule, "importer": importer, "imported": imported}
                for rule, importer, imported in sorted(baseline.violations - violation_keys)
            ],
        },
        "metrics": coupling_metrics(graph, cycle_kinds | layer_kinds, top),
    }


def _shorten_path(path: list[str], limit: int = 10) -> str:
    if len(path) <= limit:
        return " -> ".join(path)
    head = " -> ".join(path[: limit - 1])
    return f"{head} -> ... ({len(path) - 1} modules in the cycle)"


def print_text_report(report: dict, *, metrics: bool) -> None:
    kinds = report["edge_kinds"]
    print(
        f"Import graph: {report['modules']} modules, {report['edges']} internal edges "
        f"(runtime {kinds[RUNTIME]}, lazy {kinds[LAZY]}, typing {kinds[TYPING]})"
    )
    cycle_kinds = "+".join(report["cycle_kinds"])
    baselined_cycles = sum(1 for cycle in report["cycles"] if cycle["baselined"])
    print(
        f"Cycles ({cycle_kinds} imports): {len(report['cycles'])} "
        f"({baselined_cycles} covered by the baseline)"
    )
    for cycle in report["cycles"]:
        if cycle["baselined"]:
            continue
        print(f"  FAIL cycle ({len(cycle['members'])} modules): {_shorten_path(cycle['path'])}")

    baselined_violations = sum(1 for item in report["violations"] if item["baselined"])
    print(
        f"Layering rules: {len(DEFAULT_RULES)} rules, {len(report['violations'])} violations "
        f"({baselined_violations} covered by the baseline)"
    )
    for violation in report["violations"]:
        if violation["baselined"]:
            continue
        print(
            f"  FAIL [{violation['rule']}] {violation['importer']} -> "
            f"{violation['imported']} ({violation['kind']}, line {violation['lineno']})"
        )
        print(f"       {violation['reason']}")

    if metrics:
        print("Coupling (fan-in: most imported modules):")
        for entry in report["metrics"]["top_fan_in"]:
            print(f"  {entry['count']:>5}  {entry['module']}")
        print("Coupling (fan-out: widest dependency footprints):")
        for entry in report["metrics"]["top_fan_out"]:
            print(f"  {entry['count']:>5}  {entry['module']}")

    stale = report["stale_baseline"]
    stale_count = len(stale["cycles"]) + len(stale["violations"])
    if stale_count:
        print(
            f"note: {stale_count} baseline entr{'y' if stale_count == 1 else 'ies'} no longer "
            "found; run --update-baseline to prune"
        )

    if report["new_cycles"] or report["new_violations"]:
        print(
            f"FAILED: {report['new_cycles']} new cycle(s) and "
            f"{report['new_violations']} new layering violation(s) not covered by the baseline"
        )
    else:
        print("OK: no new import-graph findings")


# ── Graph rendering ────────────────────────────────────────────────────────


def _collapse(name: str, depth: int) -> str:
    if depth <= 0:
        return name
    return ".".join(name.split(".")[:depth])


def collapsed_edges(
    graph: ImportGraph,
    kinds: set[str],
    *,
    collapse: int,
    focus: str | None,
    exclude: list[str],
) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for edge in graph.edges.values():
        if not edge.kinds & kinds:
            continue
        if focus and not (_under(edge.source, focus) or _under(edge.target, focus)):
            continue
        if any(_under(edge.source, item) or _under(edge.target, item) for item in exclude):
            continue
        source = _collapse(edge.source, collapse)
        target = _collapse(edge.target, collapse)
        if source != target:
            counts[(source, target)] += 1
    return counts


def render_mermaid(edges: Counter[tuple[str, str]]) -> str:
    names = sorted({name for pair in edges for name in pair})
    ids = {name: f"n{position}" for position, name in enumerate(names)}
    lines = ["flowchart LR"]
    for name in names:
        lines.append(f'  {ids[name]}["{name}"]')
    for (source, target), count in sorted(edges.items()):
        arrow = f" -->|{count}| " if count > 1 else " --> "
        lines.append(f"  {ids[source]}{arrow}{ids[target]}")
    return "\n".join(lines)


def render_dot(edges: Counter[tuple[str, str]]) -> str:
    lines = [
        "digraph imports {",
        "  rankdir=LR;",
        '  node [shape=box, fontname="Helvetica"];',
    ]
    for name in sorted({name for pair in edges for name in pair}):
        lines.append(f'  "{name}";')
    for (source, target), count in sorted(edges.items()):
        label = f' [label="{count}"]' if count > 1 else ""
        lines.append(f'  "{source}" -> "{target}"{label};')
    lines.append("}")
    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────────────


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="audit_import_graph",
        description="Audit the internal import graph: cycles, layering, coupling, diagrams.",
    )
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=DEFAULT_ROOT,
        help="package root to scan (default: src/med_research)",
    )
    parser.add_argument(
        "--baseline",
        type=pathlib.Path,
        default=DEFAULT_BASELINE,
        help="baseline JSON with accepted findings (default: scripts/import_graph_baseline.json)",
    )
    parser.add_argument(
        "--no-baseline",
        action="store_true",
        help="ignore the baseline and fail on every finding",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="rewrite the baseline with the current findings and exit 0",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "mermaid", "dot"),
        default="text",
        help="report format (mermaid/dot render the dependency diagram)",
    )
    parser.add_argument(
        "--include-lazy",
        action="store_true",
        help="count imports inside function bodies as cycle edges",
    )
    parser.add_argument(
        "--include-typing",
        action="store_true",
        help="count TYPE_CHECKING imports as cycle edges and layer violations",
    )
    parser.add_argument(
        "--collapse",
        type=int,
        default=2,
        metavar="DEPTH",
        help="collapse diagram nodes to DEPTH dotted components (0 = full names)",
    )
    parser.add_argument(
        "--focus",
        metavar="PREFIX",
        help="diagram only edges touching this module prefix",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PREFIX",
        help="diagram only: drop edges touching this prefix (repeatable)",
    )
    parser.add_argument("--metrics", action="store_true", help="print coupling hotspots")
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="number of coupling entries to keep (default: 10)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: package root '{root}' does not exist", file=sys.stderr)
        return 2

    try:
        graph = build_graph(root)
    except (OSError, SyntaxError) as exc:
        print(f"error: cannot read the package tree: {exc}", file=sys.stderr)
        return 2

    cycle_kinds = {RUNTIME}
    if args.include_lazy:
        cycle_kinds.add(LAZY)
    if args.include_typing:
        cycle_kinds.add(TYPING)
    layer_kinds = {RUNTIME, LAZY}
    if args.include_typing:
        layer_kinds.add(TYPING)

    if args.format in {"mermaid", "dot"}:
        edges = collapsed_edges(
            graph,
            cycle_kinds | layer_kinds,
            collapse=args.collapse,
            focus=args.focus,
            exclude=args.exclude,
        )
        print(render_mermaid(edges) if args.format == "mermaid" else render_dot(edges))
        return 0

    baseline = Baseline()
    if not args.no_baseline and args.baseline.exists():
        try:
            baseline = load_baseline(args.baseline)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            print(f"error: cannot read baseline '{args.baseline}': {exc}", file=sys.stderr)
            return 2

    report = build_report(
        graph,
        cycle_kinds=cycle_kinds,
        layer_kinds=layer_kinds,
        rules=DEFAULT_RULES,
        baseline=baseline,
        top=max(args.top, 0),
    )

    if args.update_baseline:
        cycles = {tuple(cycle["members"]) for cycle in report["cycles"]}
        violations = {
            (item["rule"], item["importer"], item["imported"]) for item in report["violations"]
        }
        payload = baseline_payload(cycles, violations)
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(
            f"Wrote {args.baseline} with {len(cycles)} cycle(s) and {len(violations)} violation(s)"
        )
        return 0

    if args.format == "json":
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_text_report(report, metrics=args.metrics)

    return 1 if report["new_cycles"] or report["new_violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
