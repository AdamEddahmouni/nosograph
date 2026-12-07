"""Orchestration of the survival analysis pipeline.

``run_survival_analysis`` is the one-call entry point: it validates flat
records, estimates Kaplan-Meier curves overall and per group, runs the
log-rank family with post-hoc pairwise comparisons, fits a Cox model when
numeric covariates are present, checks proportional hazards, and returns a
deterministic, JSON-serializable report with a plain-language summary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict

import numpy as np

from med_research.pipeline.survival_analysis.cox import (
    CoxFit,
    cox_ph,
    proportional_hazards_test,
)
from med_research.pipeline.survival_analysis.data import (
    SurvivalDataset,
    prepare_survival_data,
    summarize_survival_data,
)
from med_research.pipeline.survival_analysis.kaplan_meier import kaplan_meier
from med_research.pipeline.survival_analysis.logrank import (
    LogRankResult,
    WeightKind,
    logrank_test,
    pairwise_logrank,
)


class SurvivalReport(TypedDict, total=False):
    """Full orchestrated survival analysis report."""

    status: str
    dataset: dict[str, Any]
    kaplan_meier: dict[str, Any]
    logrank: LogRankResult
    pairwise: list[dict[str, Any]]
    cox: CoxFit | dict[str, Any]
    ph_test: dict[str, Any]
    summary: dict[str, Any]


def _stratum_labels(records: Sequence[Mapping[str, Any]], strata: str | None) -> list[str] | None:
    if strata is None:
        return None
    labels: list[str] = []
    for index, record in enumerate(records):
        value = record.get(strata)
        if value is None or str(value).strip() == "":
            raise ValueError(f"Row {index + 1}: stratum column {strata!r} is empty")
        labels.append(str(value).strip())
    return labels


def _varying_covariates(dataset: SurvivalDataset) -> tuple[list[str], list[str]]:
    usable: list[str] = []
    dropped: list[str] = []
    for name in dataset.covariates:
        values = np.array([subject.covariates[name] for subject in dataset.subjects])
        if np.std(values, ddof=1) > 0:
            usable.append(name)
        else:
            dropped.append(name)
    return usable, dropped


def _cox_section(
    dataset: SurvivalDataset,
    *,
    ties: str,
    test_proportional_hazards: bool,
    notes: list[str],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    times = dataset.times()
    events = dataset.events()
    usable, dropped = _varying_covariates(dataset)
    for name in dropped:
        notes.append(f"Covariate {name!r} is constant and was dropped from the Cox model.")
    if not usable:
        return (
            {
                "status": "skipped",
                "reason": "No non-constant numeric covariates were supplied.",
            },
            None,
        )
    if dataset.n_events <= len(usable):
        return (
            {
                "status": "skipped",
                "reason": (
                    f"{dataset.n_events} observed events are not enough to estimate "
                    f"{len(usable)} covariates."
                ),
            },
            None,
        )

    names, matrix = dataset.covariate_matrix(usable)
    covariates = {name: matrix[:, index] for index, name in enumerate(names)}
    fit = cox_ph(times, events, covariates, ties=ties)
    ph_result = (
        proportional_hazards_test(times, events, covariates, ties=ties)
        if test_proportional_hazards
        else None
    )
    return fit, ph_result


def _summary(
    dataset: SurvivalDataset,
    km: dict[str, Any],
    logrank: LogRankResult | None,
    cox: dict[str, Any],
    ph_result: dict[str, Any] | None,
    notes: list[str],
) -> dict[str, Any]:
    median = {"overall": km["overall"].get("median_survival")}
    median.update(
        {label: curve.get("median_survival") for label, curve in km.get("by_group", {}).items()}
    )

    logrank_pval = logrank.get("pval") if logrank is not None else None
    if logrank_pval is not None:
        if logrank_pval < 0.05:
            notes.append(f"Survival differs across groups (log-rank p = {logrank_pval:.3g}).")
        else:
            notes.append(
                "No evidence of survival differences across groups "
                f"(log-rank p = {logrank_pval:.3g})."
            )

    cox_entries: list[dict[str, Any]] = []
    ph_violations: list[str] = []
    if "coefficients" in cox:
        for entry in cox["coefficients"]:
            cox_entries.append(
                {
                    "name": entry["name"],
                    "hazard_ratio": entry["hazard_ratio"],
                    "ci_lower": entry["ci_lower"],
                    "ci_upper": entry["ci_upper"],
                    "pval": entry["pval"],
                }
            )
            if entry["pval"] < 0.05:
                notes.append(
                    f"Cox HR for {entry['name']} = {entry['hazard_ratio']:.3g} "
                    f"(95% CI {entry['ci_lower']:.3g}-{entry['ci_upper']:.3g}, "
                    f"p = {entry['pval']:.3g})."
                )
    if ph_result is not None:
        ph_violations = [
            entry["name"]
            for entry in ph_result.get("per_covariate", [])
            if entry.get("pval") is not None and entry["pval"] < 0.05
        ]
        if ph_violations:
            notes.append(
                "Proportional hazards may be violated for "
                f"{', '.join(ph_violations)}; interpret those hazard ratios cautiously."
            )

    censoring = dataset.n_censored / dataset.n if dataset.n else 0.0
    notes.insert(
        0,
        f"{dataset.n_events} of {dataset.n} subjects had an observed event "
        f"({censoring:.0%} censored).",
    )
    notes.append(
        "Survival analysis describes associations in observational data; it is "
        "research output, not clinical advice."
    )
    return {
        "median_survival": median,
        "logrank_pval": logrank_pval,
        "significant_logrank": bool(logrank_pval is not None and logrank_pval < 0.05),
        "cox_estimates": cox_entries,
        "ph_violations": ph_violations,
        "notes": notes,
    }


def run_survival_analysis(
    records: Sequence[Mapping[str, Any]],
    *,
    time: str = "time",
    event: str = "event",
    group: str = "group",
    covariates: Sequence[str] | None = None,
    strata: str | None = None,
    tau: float | None = None,
    ties: str = "efron",
    weight: WeightKind = "logrank",
    fh_q: float = 0.0,
    fh_p: float = 0.0,
    confidence: float = 0.95,
    test_proportional_hazards: bool = True,
) -> SurvivalReport:
    """Run the full survival analysis on flat records.

    Args:
        records: One mapping per subject with time/event/group/covariate keys.
        time: Follow-up duration column.
        event: Event indicator column.
        group: Group label column.
        covariates: Explicit covariate columns (auto-detected when omitted).
        strata: Optional column used to stratify the log-rank test.
        tau: RMST horizon (defaults to the largest follow-up time).
        ties: Cox tie handling, ``"efron"`` or ``"breslow"``.
        weight: Log-rank weight variant.
        fh_q: Fleming-Harrington q exponent.
        fh_p: Fleming-Harrington p exponent.
        confidence: Interval level for KM curves.
        test_proportional_hazards: Run the interaction-based PH check.

    Returns:
        A deterministic report with ``dataset``, ``kaplan_meier``,
        ``logrank``/``pairwise`` (multi-group), ``cox``/``ph_test``
        (covariates), and a plain-language ``summary``.
    """

    rows = [dict(record) for record in records]
    dataset = prepare_survival_data(
        rows,
        time=time,
        event=event,
        group=group,
        covariates=covariates,
    )
    times = dataset.times()
    events = dataset.events()
    labels = dataset.group_labels()
    stratum_labels = _stratum_labels(rows, strata)
    notes: list[str] = []

    curves: dict[str, Any] = {
        "overall": kaplan_meier(times, events, label="all", tau=tau, confidence=confidence),
        "by_group": {},
    }
    if len(dataset.groups) > 1:
        for label in dataset.groups:
            mask = dataset.group_mask(label)
            curves["by_group"][label] = kaplan_meier(
                times[mask], events[mask], label=label, tau=tau, confidence=confidence
            )

    report: SurvivalReport = {
        "status": "ready" if dataset.n_events else "insufficient_data",
        "dataset": summarize_survival_data(dataset),
        "kaplan_meier": curves,
    }
    if not dataset.n_events:
        notes.append("No events were observed; only descriptive survival estimates are available.")
        report["summary"] = _summary(dataset, curves, None, {}, None, notes)
        return report

    logrank: LogRankResult | None = None
    if len(dataset.groups) > 1:
        logrank = logrank_test(
            times,
            events,
            labels,
            strata=stratum_labels,
            weight=weight,
            fh_q=fh_q,
            fh_p=fh_p,
        )
        report["logrank"] = logrank
        report["pairwise"] = pairwise_logrank(
            times,
            events,
            labels,
            strata=stratum_labels,
            weight=weight,
            fh_q=fh_q,
            fh_p=fh_p,
        )

    cox, ph_result = _cox_section(
        dataset,
        ties=ties,
        test_proportional_hazards=test_proportional_hazards,
        notes=notes,
    )
    report["cox"] = cox
    if ph_result is not None:
        report["ph_test"] = ph_result

    report["summary"] = _summary(dataset, curves, logrank, cox, ph_result, notes)
    return report
