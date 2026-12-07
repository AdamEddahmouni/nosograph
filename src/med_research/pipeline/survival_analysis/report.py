"""Deterministic Markdown rendering of a survival analysis report."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _number(value: Any, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    if not rows:
        return ["_No rows._", ""]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows)
    lines.append("")
    return lines


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a ``SurvivalReport`` as a human-readable Markdown document."""

    dataset = report.get("dataset", {})
    lines = ["# Survival analysis report", ""]
    lines.append(f"- Status: **{report.get('status', 'unknown')}**")
    lines.append(
        f"- Subjects: **{dataset.get('n')}** "
        f"({dataset.get('n_events')} events, {dataset.get('n_censored')} censored)"
    )
    lines.append(
        f"- Follow-up: {_number(dataset.get('follow_up_min'))} to "
        f"{_number(dataset.get('follow_up_max'))}"
    )
    groups = dataset.get("groups", {})
    if groups:
        lines.append(
            "- Groups: " + ", ".join(f"{name} (n={info['n']})" for name, info in groups.items())
        )
    covariates = dataset.get("covariates", [])
    if covariates:
        lines.append("- Covariates: " + ", ".join(covariates))
    lines.append("")

    curves = report.get("kaplan_meier", {})
    if curves:
        lines.extend(["## Kaplan-Meier", ""])
        rows: list[list[Any]] = []
        entries = [("overall", curves.get("overall"))]
        entries.extend(curves.get("by_group", {}).items())
        for label, curve in entries:
            if not curve:
                continue
            rmst = curve.get("rmst", {})
            rows.append(
                [
                    label,
                    curve.get("n"),
                    curve.get("n_events"),
                    _number(curve.get("median_survival")),
                    f"{_number(rmst.get('rmst'))} (tau={_number(rmst.get('tau'))})",
                ]
            )
        lines.extend(_table(["group", "n", "events", "median survival", "RMST"], rows))

    logrank = report.get("logrank")
    if logrank:
        lines.extend(["## Log-rank test", ""])
        lines.append(f"- Weight: **{logrank.get('weight')}** (strata: {logrank.get('n_strata')})")
        lines.append(
            f"- chi-square = **{_number(logrank.get('statistic'))}**, "
            f"df = {logrank.get('df')}, p = **{_number(logrank.get('pval'))}**"
        )
        lines.append("")
        pairwise = report.get("pairwise") or []
        if pairwise:
            lines.extend(
                _table(
                    ["comparison", "chi-square", "p", "BH-adjusted p"],
                    [
                        [
                            f"{entry['group_a']} vs {entry['group_b']}",
                            _number(entry.get("statistic")),
                            _number(entry.get("pval")),
                            _number(entry.get("p_adjusted")),
                        ]
                        for entry in pairwise
                    ],
                )
            )

    cox = report.get("cox", {})
    if cox:
        lines.extend(["## Cox proportional hazards", ""])
        if cox.get("status") == "skipped":
            lines.append(f"_Skipped: {cox.get('reason')}_")
            lines.append("")
        elif cox.get("coefficients"):
            lines.extend(
                _table(
                    ["covariate", "HR", "95% CI", "p"],
                    [
                        [
                            entry["name"],
                            _number(entry["hazard_ratio"]),
                            f"{_number(entry['ci_lower'])}-{_number(entry['ci_upper'])}",
                            _number(entry["pval"]),
                        ]
                        for entry in cox["coefficients"]
                    ],
                )
            )
            lines.append(
                f"- Concordance: {_number(cox.get('concordance'))} · "
                f"iterations: {cox.get('iterations')} · "
                f"converged: {_number(cox.get('converged'))}"
            )
            lines.extend(
                _table(
                    ["test", "chi-square", "df", "p"],
                    [
                        [
                            cox[key]["name"],
                            _number(cox[key]["statistic"]),
                            cox[key]["df"],
                            _number(cox[key]["pval"]),
                        ]
                        for key in ("likelihood_ratio", "wald", "score")
                        if key in cox
                    ],
                )
            )

    ph_test = report.get("ph_test")
    if ph_test:
        lines.extend(["## Proportional hazards check", ""])
        lines.extend(
            _table(
                ["covariate", "chi-square", "p"],
                [
                    [
                        entry["name"],
                        _number(entry.get("statistic")),
                        _number(entry.get("pval", entry.get("error"))),
                    ]
                    for entry in ph_test.get("per_covariate", [])
                ],
            )
        )
        global_test = ph_test.get("global_test")
        if global_test:
            lines.append(
                f"- Global: chi-square = {_number(global_test['statistic'])}, "
                f"df = {global_test['df']}, p = {_number(global_test['pval'])}"
            )
            lines.append("")

    summary = report.get("summary", {})
    notes = summary.get("notes", [])
    if notes:
        lines.extend(["## Notes", ""])
        lines.extend(f"- {note}" for note in notes)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_markdown(report: Mapping[str, Any], path: str) -> str:
    """Render and write a Markdown report; returns the written path."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_markdown(report), encoding="utf-8")
    return str(destination)
