"""Deterministic Markdown rendering of a meta-analysis report."""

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
        if value != value:  # NaN
            return "n/a"
        return f"{value:.{digits}g}"
    return str(value)


def _percent(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.0%}"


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


def _pooled_row(label: str, estimate: Mapping[str, Any]) -> list[Any]:
    return [
        label,
        _number(estimate.get("estimate")),
        _number(estimate.get("se")),
        f"{_number(estimate.get('ci_lower'))} to {_number(estimate.get('ci_upper'))}",
        _number(estimate.get("pval")),
        _number(estimate.get("tau2")),
    ]


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a ``MetaAnalysisReport`` as a human-readable Markdown document."""

    dataset = report.get("dataset", {})
    lines = ["# Meta-analysis report", ""]
    lines.append(f"- Status: **{report.get('status', 'unknown')}**")
    lines.append(f"- Studies: **{dataset.get('k')}**")
    if report.get("measure"):
        lines.append(f"- Effect measure: `{report['measure']}`")
    groups = dataset.get("groups", {})
    if groups:
        lines.append(
            "- Groups: " + ", ".join(f"{name} (n={count})" for name, count in groups.items())
        )
    moderators = dataset.get("moderators", [])
    if moderators:
        lines.append("- Moderators: " + ", ".join(moderators))
    lines.append("")

    pooled = report.get("pooled", {})
    if pooled:
        lines.extend(["## Pooled effects", ""])
        rows = []
        for key, label in (("fixed", "Fixed effect"), ("random", "Random effects")):
            if key in pooled:
                rows.append(_pooled_row(label, pooled[key]))
        lines.extend(_table(["model", "estimate", "SE", "95% CI", "p", "tau²"], rows))
        random = pooled.get("random")
        if random:
            lines.append(
                f"- Inference: **{random.get('ci_method', 'wald')}** · "
                f"tau² estimator: **{random.get('tau2_method', 'n/a')}**"
            )
            lines.append("")

    heterogeneity = report.get("heterogeneity")
    if heterogeneity:
        lines.extend(["## Heterogeneity", ""])
        lines.append(
            f"- Q = **{_number(heterogeneity.get('q'))}** on {heterogeneity.get('df')} df, "
            f"p = **{_number(heterogeneity.get('pval'))}**"
        )
        lines.append(
            f"- I² = **{_percent(heterogeneity.get('i_squared'))}** "
            f"({_percent(heterogeneity.get('i_squared_ci_lower'))} to "
            f"{_percent(heterogeneity.get('i_squared_ci_upper'))}), "
            f"H² = {_number(heterogeneity.get('h_squared'))}"
        )
        lines.append("")

    prediction = report.get("prediction_interval")
    if prediction:
        lines.extend(["## Prediction interval", ""])
        if prediction.get("available"):
            lines.append(
                f"- {_percent(prediction.get('level'))} interval for a future study: "
                f"**{_number(prediction.get('lower'))} to {_number(prediction.get('upper'))}** "
                f"(t on {prediction.get('df')} df)"
            )
        else:
            lines.append(f"_Unavailable: {prediction.get('reason')}_")
        lines.append("")

    studies = report.get("studies") or []
    if studies:
        lines.extend(["## Studies", ""])
        lines.extend(
            _table(
                ["study", "group", "effect", "SE", "weight", "95% CI"],
                [
                    [
                        entry["study"],
                        entry.get("group", "all"),
                        _number(entry.get("effect")),
                        _number(entry.get("se")),
                        _percent(entry.get("weight")),
                        f"{_number(entry.get('ci_lower'))} to {_number(entry.get('ci_upper'))}",
                    ]
                    for entry in studies
                ],
            )
        )

    leave_one_out = report.get("leave_one_out") or []
    if leave_one_out:
        lines.extend(["## Leave-one-out", ""])
        lines.extend(
            _table(
                ["omitted", "estimate", "95% CI", "p", "I²", "delta", "influential"],
                [
                    [
                        entry["study"],
                        _number(entry.get("estimate")),
                        f"{_number(entry.get('ci_lower'))} to {_number(entry.get('ci_upper'))}",
                        _number(entry.get("pval")),
                        _percent(entry.get("i_squared")),
                        _number(entry.get("delta")),
                        _number(entry.get("influential")),
                    ]
                    for entry in leave_one_out
                ],
            )
        )

    influence = report.get("influence") or []
    if influence:
        lines.extend(["## Influence diagnostics", ""])
        lines.extend(
            _table(
                ["study", "std. residual", "leverage", "Cook's D", "DFBETAS", "influential"],
                [
                    [
                        entry["study"],
                        _number(entry.get("standardized_residual")),
                        _number(entry.get("hat")),
                        _number(entry.get("cook_distance")),
                        _number(entry.get("dfbetas")),
                        _number(entry.get("influential")),
                    ]
                    for entry in influence
                ],
            )
        )

    bias = report.get("publication_bias")
    if bias:
        lines.extend(["## Publication bias", ""])
        egger = bias.get("egger", {})
        if egger.get("available"):
            lines.append(
                f"- Egger intercept = **{_number(egger.get('intercept'))}** "
                f"(SE {_number(egger.get('se'))}, t = {_number(egger.get('t'))}, "
                f"p = **{_number(egger.get('pval'))}**)"
            )
        else:
            lines.append(f"- Egger: unavailable ({egger.get('reason', 'n/a')})")
        begg = bias.get("begg", {})
        if begg.get("available"):
            lines.append(
                f"- Begg tau = **{_number(begg.get('tau'))}** (p = **{_number(begg.get('pval'))}**)"
            )
        else:
            lines.append(f"- Begg: unavailable ({begg.get('reason', 'n/a')})")
        trim_fill = bias.get("trim_and_fill", {})
        if trim_fill.get("available"):
            lines.append(
                f"- Trim-and-fill: **{trim_fill.get('n_filled')}** missing studies on the "
                f"{trim_fill.get('side')} side; adjusted estimate "
                f"**{_number(trim_fill.get('estimate'))}** "
                f"({_number(trim_fill.get('ci_lower'))} to {_number(trim_fill.get('ci_upper'))})"
            )
        else:
            lines.append(f"- Trim-and-fill: unavailable ({trim_fill.get('reason', 'n/a')})")
        pet_peese = bias.get("pet_peese", {})
        if pet_peese.get("available"):
            lines.append(
                f"- PET-PEESE: {pet_peese.get('conditional_method', 'n/a')} estimate "
                f"**{_number(pet_peese.get('conditional_estimate'))}** "
                f"(PET p = {_number(pet_peese.get('pet', {}).get('pval'))}, "
                f"PEESE p = {_number(pet_peese.get('peese', {}).get('pval'))})"
            )
        lines.append(f"- Rosenthal fail-safe N: **{bias.get('fail_safe_n', 'n/a')}**")
        lines.append("")

    subgroups = report.get("subgroups")
    if subgroups:
        lines.extend(["## Subgroups", ""])
        lines.extend(
            _table(
                ["group", "k", "estimate", "SE", "95% CI", "p"],
                [
                    [
                        name,
                        entry.get("k"),
                        _number(entry.get("estimate")),
                        _number(entry.get("se")),
                        f"{_number(entry.get('ci_lower'))} to {_number(entry.get('ci_upper'))}",
                        _number(entry.get("pval")),
                    ]
                    for name, entry in subgroups.get("groups", {}).items()
                ],
            )
        )
        lines.append(
            f"- Q-between = **{_number(subgroups.get('q_between'))}** on "
            f"{subgroups.get('df_between')} df (p = **{_number(subgroups.get('pval'))}**), "
            f"common tau² = {_number(subgroups.get('tau2'))}"
        )
        lines.append("")

    regression = report.get("meta_regression")
    if regression:
        lines.extend(["## Meta-regression", ""])
        lines.extend(
            _table(
                ["term", "estimate", "SE", "95% CI", "t/z", "p"],
                [
                    [
                        entry["name"],
                        _number(entry.get("estimate")),
                        _number(entry.get("se")),
                        f"{_number(entry.get('ci_lower'))} to {_number(entry.get('ci_upper'))}",
                        _number(entry.get("statistic")),
                        _number(entry.get("pval")),
                    ]
                    for entry in regression.get("coefficients", [])
                ],
            )
        )
        lines.append(
            f"- Omnibus QM = **{_number(regression.get('qm'))}** on {regression.get('qm_df')} df "
            f"(p = **{_number(regression.get('qm_pval'))}**)"
        )
        lines.append(
            f"- Residual Q = {_number(regression.get('qe'))} on {regression.get('qe_df')} df "
            f"(p = {_number(regression.get('qe_pval'))}), "
            f"R² analog = {_number(regression.get('r_squared'))}, "
            f"tau² = {_number(regression.get('tau2'))}"
        )
        lines.append("")

    summary = report.get("summary", {})
    notes = summary.get("notes", [])
    if notes:
        lines.extend(["## Notes", ""])
        lines.extend(f"- {note}" for note in notes)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_markdown(report: Mapping[str, Any], path: str | Path) -> Path:
    """Render and write a Markdown report; returns the written path."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_markdown(report), encoding="utf-8")
    return destination
