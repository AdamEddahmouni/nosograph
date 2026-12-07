"""Orchestration of the meta-analysis pipeline.

``run_meta_analysis`` is the one-call entry point: it validates study-level
effects, pools them under fixed- and random-effects models, reports
heterogeneity, a prediction interval, leave-one-out and influence
diagnostics, publication-bias tests, and subgroup or meta-regression analyses
when groups or moderators are supplied. The result is a deterministic,
JSON-serializable report with a plain-language summary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict

import numpy as np
from scipy import stats

from med_research.pipeline.meta_analysis.bias import (
    begg_test,
    egger_test,
    fail_safe_n,
    pet_peese,
    trim_and_fill,
)
from med_research.pipeline.meta_analysis.data import (
    StudyEffect,
    prepare_studies,
    summarize_studies,
)
from med_research.pipeline.meta_analysis.effects import back_transform
from med_research.pipeline.meta_analysis.estimators import (
    HeterogeneityResult,
    MetaEstimate,
    Tau2Method,
    fixed_effect,
    heterogeneity,
    prediction_interval,
    random_effects,
)
from med_research.pipeline.meta_analysis.moderators import (
    MetaRegressionResult,
    meta_regression,
    subgroup_analysis,
)
from med_research.pipeline.meta_analysis.sensitivity import (
    InfluenceEntry,
    LeaveOneOutEntry,
    influence_diagnostics,
    leave_one_out,
)


class MetaAnalysisReport(TypedDict, total=False):
    """Full orchestrated meta-analysis report."""

    status: str
    measure: str | None
    dataset: dict[str, Any]
    studies: list[dict[str, Any]]
    pooled: dict[str, MetaEstimate]
    heterogeneity: HeterogeneityResult
    prediction_interval: dict[str, Any]
    leave_one_out: list[LeaveOneOutEntry]
    influence: list[InfluenceEntry]
    publication_bias: dict[str, Any]
    subgroups: dict[str, Any] | None
    meta_regression: MetaRegressionResult | None
    summary: dict[str, Any]


def _study_rows(
    studies: Sequence[StudyEffect],
    random: MetaEstimate,
    *,
    level: float,
) -> list[dict[str, Any]]:
    """Per-study effects with random-effects weights and Wald intervals."""

    tau2 = float(random.get("tau2", 0.0))
    weights = np.array([1.0 / (study.variance + tau2) for study in studies])
    total = float(np.sum(weights))
    z_critical = float(stats.norm.ppf(0.5 + level / 2))
    rows: list[dict[str, Any]] = []
    for study, weight in zip(studies, weights, strict=True):
        rows.append(
            {
                "study": study.study,
                "group": study.group,
                "effect": study.effect,
                "se": study.se,
                "variance": study.variance,
                "weight": float(weight / total),
                "ci_lower": study.effect - z_critical * study.se,
                "ci_upper": study.effect + z_critical * study.se,
            }
        )
    return rows


def _interpretation(
    measure: str | None, estimate: float, ci_lower: float, ci_upper: float
) -> str | None:
    if measure is None:
        return None
    key = measure.strip().lower()
    if key in {"or", "rr", "logit", "z", "fisher_z"}:
        return (
            f"On the original scale the pooled estimate is "
            f"{back_transform(estimate, key):.3g} "
            f"(interval {back_transform(ci_lower, key):.3g} to "
            f"{back_transform(ci_upper, key):.3g})."
        )
    return None


def _summary(
    random: MetaEstimate,
    heterogeneity_result: HeterogeneityResult,
    prediction: Mapping[str, Any] | None,
    publication_bias: Mapping[str, Any] | None,
    subgroups: Mapping[str, Any] | None,
    meta_regression_result: Mapping[str, Any] | None,
    leave_one_out_entries: Sequence[LeaveOneOutEntry],
    measure: str | None,
) -> dict[str, Any]:
    estimate = float(random["estimate"])
    ci_lower = float(random["ci_lower"])
    ci_upper = float(random["ci_upper"])
    pval = float(random["pval"])
    i_squared = float(heterogeneity_result.get("i_squared", 0.0))
    notes: list[str] = [
        f"Random-effects pooled estimate {estimate:.3g} "
        f"({random.get('level', 0.95):.0%} CI {ci_lower:.3g} to {ci_upper:.3g}, "
        f"p = {pval:.3g}) across {random['k']} studies."
    ]

    interpretation = _interpretation(measure, estimate, ci_lower, ci_upper)
    if interpretation:
        notes.append(interpretation)

    if i_squared >= 75:
        notes.append(
            f"Between-study heterogeneity is considerable (I-squared = {i_squared:.0%}); "
            "the pooled estimate should be interpreted cautiously."
        )
    elif i_squared >= 50:
        notes.append(f"Between-study heterogeneity is substantial (I-squared = {i_squared:.0%}).")
    elif i_squared >= 25:
        notes.append(f"Between-study heterogeneity is moderate (I-squared = {i_squared:.0%}).")

    if prediction is not None and prediction.get("available"):
        lower = float(prediction["lower"])
        upper = float(prediction["upper"])
        if (ci_lower > 0 or ci_upper < 0) and lower <= 0 <= upper:
            notes.append(
                "The prediction interval includes no effect, so a future study "
                "could plausibly differ in direction."
            )

    if publication_bias:
        egger = publication_bias.get("egger", {})
        if egger.get("available") and egger.get("pval") is not None and egger["pval"] < 0.05:
            notes.append(
                "Egger's test suggests funnel-plot asymmetry (p = "
                f"{egger['pval']:.3g}); small-study effects or publication bias are possible."
            )
        trim_fill = publication_bias.get("trim_and_fill", {})
        if trim_fill.get("available") and trim_fill.get("n_filled", 0) > 0:
            notes.append(
                f"Trim-and-fill estimates {trim_fill['n_filled']} missing studies; "
                f"the adjusted estimate is {trim_fill['estimate']:.3g}."
            )

    if subgroups and subgroups.get("pval") is not None and subgroups["pval"] < 0.05:
        notes.append(
            f"Subgroup effects differ (Q-between p = {subgroups['pval']:.3g} across "
            f"{len(subgroups.get('groups', {}))} groups)."
        )
    if (
        meta_regression_result
        and meta_regression_result.get("qm_pval") is not None
        and meta_regression_result["qm_pval"] < 0.05
    ):
        notes.append(
            "Meta-regression moderators explain a significant share of the "
            f"heterogeneity (Wald p = {meta_regression_result['qm_pval']:.3g})."
        )

    influential = [entry["study"] for entry in leave_one_out_entries if entry.get("influential")]
    if influential:
        notes.append(
            "Leave-one-out analysis flags influential studies: " + ", ".join(influential) + "."
        )

    notes.append(
        "Meta-analysis summarizes observational evidence; it is research output, "
        "not clinical advice."
    )
    return {
        "k": random["k"],
        "estimate": estimate,
        "se": float(random["se"]),
        "pval": pval,
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "tau2": float(random.get("tau2", 0.0)),
        "i_squared": i_squared,
        "ci_method": random.get("ci_method", "wald"),
        "significant": bool(ci_lower > 0 or ci_upper < 0),
        "notes": notes,
    }


def run_meta_analysis(
    records: Sequence[Mapping[str, Any]],
    *,
    effect: str = "effect",
    se: str = "se",
    variance: str = "variance",
    study: str = "study",
    group: str = "group",
    moderators: Sequence[str] | None = None,
    measure: str | None = None,
    tau2_method: Tau2Method = "reml",
    hksj: bool = True,
    level: float = 0.95,
    prediction: bool = True,
    leave_one_out_analysis: bool = True,
    publication_bias: bool = True,
    subgroup_test: bool = True,
    meta_regression_test: bool = True,
) -> MetaAnalysisReport:
    """Run the full meta-analysis on flat study records.

    Args:
        records: One mapping per study with an effect and a standard error
            (or variance) plus optional study/group/moderator columns.
        effect: Effect column.
        se: Standard-error column.
        variance: Variance column used when ``se`` is absent.
        study: Study-name column.
        group: Group column for subgroup analysis.
        moderators: Explicit numeric moderator columns for meta-regression.
        measure: Optional effect measure label (``or``, ``rr``, ``rd``,
            ``md``, ``smd``, ``z``, ``logit``, ``ft``) used to annotate the
            summary on the original scale.
        tau2_method: Between-study variance estimator (``dl``, ``pm``,
            ``ml`` or ``reml``).
        hksj: Use Hartung-Knapp-Sidik-Jonkman inference for the pooled effect.
        level: Confidence level.
        prediction: Report a prediction interval for a future study.
        leave_one_out_analysis: Run leave-one-out and influence diagnostics.
        publication_bias: Run Egger, Begg, trim-and-fill, PET-PEESE and
            fail-safe N.
        subgroup_test: Run subgroup analysis when more than one group exists.
        meta_regression_test: Run meta-regression when moderators are given.

    Returns:
        A deterministic report with ``dataset``, per-study rows, ``pooled``
        fixed/random estimates, heterogeneity, prediction interval, sensitivity
        diagnostics, publication-bias tests, optional subgroup/meta-regression
        sections, and a plain-language ``summary``.
    """

    if not 0 < level < 1:
        raise ValueError("level must lie strictly between 0 and 1")
    studies = prepare_studies(
        records,
        effect=effect,
        se=se,
        variance=variance,
        study=study,
        group=group,
        moderators=moderators,
    )
    k = len(studies)
    y = np.array([entry.effect for entry in studies], dtype=float)
    v = np.array([entry.variance for entry in studies], dtype=float)
    dataset = summarize_studies(studies)

    report: MetaAnalysisReport = {
        "status": "ready" if k >= 2 else "insufficient_studies",
        "measure": measure,
        "dataset": dataset,
        "pooled": {"fixed": fixed_effect(y, v, level=level)},
    }
    if k < 2:
        report["summary"] = {
            "k": k,
            "notes": ["At least two studies are required for pooling and heterogeneity."],
        }
        return report

    random = random_effects(y, v, tau2_method=tau2_method, hksj=hksj, level=level)
    report["pooled"]["random"] = random
    heterogeneity_result = heterogeneity(y, v, level=level)
    report["heterogeneity"] = heterogeneity_result
    prediction = (
        prediction_interval(
            float(random["estimate"]), float(random["se"]), float(random["tau2"]), k, level=level
        )
        if prediction
        else None
    )
    if prediction is not None:
        report["prediction_interval"] = prediction
    report["studies"] = _study_rows(studies, random, level=level)

    leave_one_out_entries: list[LeaveOneOutEntry] = []
    if leave_one_out_analysis and k >= 3:
        ids = [entry.study for entry in studies]
        leave_one_out_entries = leave_one_out(
            y, v, study_ids=ids, tau2_method=tau2_method, hksj=hksj
        )
        report["leave_one_out"] = leave_one_out_entries
        report["influence"] = influence_diagnostics(y, v, study_ids=ids, tau2_method=tau2_method)

    bias: dict[str, Any] | None = None
    if publication_bias and k >= 3:
        bias = {
            "egger": egger_test(y, v),
            "begg": begg_test(y, v),
            "trim_and_fill": trim_and_fill(y, v, tau2_method=tau2_method),
            "pet_peese": pet_peese(y, v),
            "fail_safe_n": fail_safe_n(y, np.sqrt(v)),
        }
        report["publication_bias"] = bias

    groups = [entry.group for entry in studies]
    subgroups: dict[str, Any] | None = None
    if subgroup_test and len(set(groups)) > 1:
        subgroups = subgroup_analysis(y, v, groups, tau2_method=tau2_method, level=level)
        report["subgroups"] = subgroups

    moderator_map = {
        name: [entry.moderators[name] for entry in studies]
        for name in dataset.get("moderators", [])
    }
    varying_moderators = {
        name: values for name, values in moderator_map.items() if len(set(values)) > 1
    }
    regression: MetaRegressionResult | None = None
    if meta_regression_test and varying_moderators and k > len(varying_moderators) + 1:
        regression = meta_regression(y, v, varying_moderators, tau2_method=tau2_method, level=level)
        report["meta_regression"] = regression

    report["summary"] = _summary(
        random,
        heterogeneity_result,
        prediction,
        bias,
        subgroups,
        regression,
        leave_one_out_entries,
        measure,
    )
    return report
