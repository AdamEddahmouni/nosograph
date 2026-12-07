"""Tests for the survival analysis pipeline package."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from scipy import optimize, stats

from med_research.pipeline.survival_analysis import (
    at_risk_table,
    benjamini_hochberg,
    concordance_index,
    cox_ph,
    kaplan_meier,
    logrank_power,
    logrank_test,
    number_at_risk,
    pairwise_logrank,
    predict_survival,
    prepare_survival_data,
    proportional_hazards_test,
    render_markdown,
    required_events,
    required_sample_size,
    rmst_difference,
    run_survival_analysis,
    schoenfeld_residuals,
    summarize_survival_data,
    survival_at,
)
from med_research.pipeline.survival_analysis.__main__ import main as survival_main
from med_research.pipeline.survival_analysis.io import load_survival_data, write_json

TIMES = [5.0, 6.0, 6.0, 2.0, 4.0]
EVENTS = [1, 0, 1, 1, 1]

RECORDS = [
    {"time": 5, "event": 1, "group": "A", "age": 40},
    {"time": 6, "event": 1, "group": "A", "age": 52},
    {"time": 6, "event": 0, "group": "A", "age": 61},
    {"time": 2, "event": 1, "group": "B", "age": 70},
    {"time": 4, "event": 1, "group": "B", "age": 55},
    {"time": 4, "event": 0, "group": "B", "age": 63},
    {"time": 8, "event": 1, "group": "B", "age": 48},
    {"time": 9, "event": 0, "group": "A", "age": 49},
    {"time": 3, "event": 1, "group": "A", "age": 58},
    {"time": 7, "event": 1, "group": "B", "age": 51},
]


def _two_group_data() -> tuple[list[float], list[int], list[str]]:
    return (
        [1.0, 2.0, 3.0, 2.0, 3.0, 4.0],
        [1, 1, 0, 1, 0, 1],
        ["A", "A", "A", "B", "B", "B"],
    )


# ── Data model ──────────────────────────────────────────────────────────


def test_prepare_survival_data_parses_and_autodetects():
    records = [
        {"time": "5", "event": "1", "group": "A", "age": "40", "note": "x"},
        {"time": "6", "event": "0", "group": "B", "age": "52", "note": "y"},
        {"time": "7", "event": True, "group": "A", "age": 61, "note": "z"},
    ]
    dataset = prepare_survival_data(records)
    assert dataset.n == 3
    assert dataset.n_events == 2
    assert dataset.n_censored == 1
    assert dataset.groups == ("A", "B")
    assert dataset.covariates == ("age",)
    assert dataset.times().tolist() == [5.0, 6.0, 7.0]
    assert dataset.events().tolist() == [True, False, True]
    assert dataset.group_mask("A").tolist() == [True, False, True]
    names, matrix = dataset.covariate_matrix()
    assert names == ["age"]
    assert matrix.shape == (3, 1)
    assert matrix[2, 0] == 61.0


def test_prepare_survival_data_explicit_columns_and_ids():
    records = [
        {"t": 1, "e": 1, "patient": "P1", "x": 1.5, "y": "a"},
        {"t": 2, "e": 0, "patient": "P2", "x": 2.5, "y": "b"},
    ]
    dataset = prepare_survival_data(
        records, time="t", event="e", subject_id="patient", covariates=["x"]
    )
    assert dataset.covariates == ("x",)
    assert dataset.groups == ("all",)
    assert [subject.subject_id for subject in dataset.subjects] == ["P1", "P2"]
    assert [subject.group for subject in dataset.subjects] == ["all", "all"]


@pytest.mark.parametrize(
    ("records", "kwargs", "match"),
    [
        ([], {}, "at least one"),
        ([{"time": -1, "event": 1}], {}, "non-negative"),
        ([{"time": float("nan"), "event": 1}], {}, "finite"),
        ([{"time": 1, "event": "maybe"}], {}, "not recognised"),
        ([{"time": 1}], {}, "missing"),
        ([{"time": 1, "event": 1, "x": "abc"}], {"covariates": ["x"]}, "not numeric"),
        ([{"time": 1, "event": 1, "x": 1}], {"covariates": ["x", "y"]}, "has no numeric"),
    ],
)
def test_prepare_survival_data_rejects_invalid_records(records, kwargs, match):
    with pytest.raises(ValueError, match=match):
        prepare_survival_data(records, **kwargs)


def test_summarize_survival_data():
    dataset = prepare_survival_data(RECORDS)
    summary = summarize_survival_data(dataset)
    assert summary["n"] == 10
    assert summary["n_events"] == 7
    assert summary["n_censored"] == 3
    assert summary["censoring_fraction"] == pytest.approx(0.3)
    assert summary["groups"]["A"] == {
        "n": 5,
        "events": 3,
        "follow_up_min": 3.0,
        "follow_up_max": 9.0,
    }
    assert summary["covariates"] == ["age"]
    assert summary["follow_up_max"] == 9.0


# ── Kaplan-Meier ─────────────────���──────────────────────────────────────


def test_kaplan_meier_hand_computed():
    km = kaplan_meier(TIMES, EVENTS)
    assert [point["time"] for point in km["points"]] == [2.0, 4.0, 5.0, 6.0]
    assert [point["at_risk"] for point in km["points"]] == [5, 4, 3, 2]
    assert [point["events"] for point in km["points"]] == [1, 1, 1, 1]
    assert [point["censored"] for point in km["points"]] == [0, 0, 0, 1]
    assert [point["survival"] for point in km["points"]] == pytest.approx([0.8, 0.6, 0.4, 0.2])
    # Greenwood: se(0.8) = sqrt(0.8^2 * 1/(5*4)).
    assert km["points"][0]["se"] == pytest.approx(math.sqrt(0.64 * 0.05))
    assert km["median_survival"] == 5.0
    assert [entry["time"] for entry in km["quantiles"]] == [4.0, 5.0, 6.0]
    assert km["n"] == 5
    assert km["n_events"] == 4
    assert km["n_censored"] == 1


def test_kaplan_meier_confidence_intervals_are_bounded():
    for method in ("plain", "log", "log-log"):
        km = kaplan_meier(TIMES, EVENTS, ci_method=method)
        for point in km["points"]:
            assert 0.0 <= point["ci_lower"] <= point["survival"] <= point["ci_upper"] <= 1.0
    plain = kaplan_meier(TIMES, EVENTS, ci_method="plain")
    loglog = kaplan_meier(TIMES, EVENTS, ci_method="log-log")
    assert plain["points"][-1]["ci_lower"] != loglog["points"][-1]["ci_lower"]
    with pytest.raises(ValueError, match="Unknown CI method"):
        kaplan_meier(TIMES, EVENTS, ci_method="bogus")


def test_kaplan_meier_rmst_matches_manual_integration():
    km = kaplan_meier(TIMES, EVENTS, tau=5.0)
    # area = 1*2 + 0.8*2 + 0.6*1
    assert km["rmst"]["rmst"] == pytest.approx(4.2)
    # A_4 = 0.6*1, A_2 = 0.8*2 + 0.6
    expected_variance = 0.6**2 * 1 / (4 * 3) + (0.8 * 2 + 0.6) ** 2 * 1 / (5 * 4)
    assert km["rmst"]["se"] == pytest.approx(math.sqrt(expected_variance))
    assert km["rmst"]["ci_lower"] <= 4.2 <= km["rmst"]["ci_upper"]
    assert km["rmst"]["tau"] == 5.0

    km_full = kaplan_meier(TIMES, EVENTS, tau=6.0)
    assert km_full["rmst"]["rmst"] == pytest.approx(4.2 + 0.4 * 1)


def test_kaplan_meier_no_events():
    km = kaplan_meier([1.0, 2.0, 3.0], [0, 0, 0], tau=5.0)
    assert km["points"] == []
    assert km["median_survival"] is None
    assert km["rmst"]["rmst"] == pytest.approx(5.0)
    assert km["rmst"]["se"] == pytest.approx(0.0)
    assert survival_at(km, 2.5) == 1.0


def test_kaplan_meier_validates_inputs():
    with pytest.raises(ValueError, match="same length"):
        kaplan_meier([1.0, 2.0], [1])
    with pytest.raises(ValueError, match="at least one"):
        kaplan_meier([], [])
    with pytest.raises(ValueError, match="non-negative"):
        kaplan_meier([-1.0], [1])
    with pytest.raises(ValueError, match="0/1"):
        kaplan_meier([1.0], [2])
    with pytest.raises(ValueError, match="confidence"):
        kaplan_meier([1.0], [1], confidence=1.5)
    with pytest.raises(ValueError, match="quantile"):
        kaplan_meier([1.0], [1], quantile_probabilities=[0.0])


def test_survival_lookup_helpers():
    km = kaplan_meier([2.0, 4.0, 6.0], [1, 1, 1])
    assert survival_at(km, 0.0) == 1.0
    assert survival_at(km, 2.0) == pytest.approx(2 / 3)
    assert survival_at(km, 3.0) == pytest.approx(2 / 3)
    assert survival_at(km, 6.0) == pytest.approx(0.0)
    assert number_at_risk([2.0, 4.0, 6.0], 4.0) == 2
    rows = at_risk_table([2.0, 4.0, 6.0], [1, 0, 1], [2.0, 4.0])
    assert [row["at_risk"] for row in rows] == [3, 2]
    assert [row["events_before"] for row in rows] == [0, 1]
    assert [row["censored_before"] for row in rows] == [0, 0]


def test_rmst_difference():
    km_a = kaplan_meier(TIMES, EVENTS, tau=3.0)
    km_b = kaplan_meier([1.0, 2.0, 3.0], [1, 1, 1], tau=3.0)
    result = rmst_difference(km_a, km_b, tau=3.0)
    assert result["rmst_a"] == pytest.approx(km_a["rmst"]["rmst"])
    assert result["rmst_b"] == pytest.approx(km_b["rmst"]["rmst"])
    assert result["difference"] == pytest.approx(result["rmst_a"] - result["rmst_b"])
    assert result["se"] == pytest.approx(
        math.sqrt(km_a["rmst"]["se"] ** 2 + km_b["rmst"]["se"] ** 2)
    )
    assert 0.0 <= result["pval"] <= 1.0
    assert result["ci_lower"] <= result["difference"] <= result["ci_upper"]

    identical = rmst_difference(km_a, km_a, tau=3.0)
    assert identical["difference"] == pytest.approx(0.0)
    assert identical["pval"] == pytest.approx(1.0)


# ── Log-rank ────────────────────────────────────────────────────────────


def test_logrank_two_groups_matches_manual_formula():
    times, events, groups = _two_group_data()
    result = logrank_test(times, events, groups)
    # Hand computation at event times 1, 2 and 4:
    #   t=1: n=6 d=1 p_A=3/6   -> O += 1, E += 0.5, V += 0.5*0.5*1
    #   t=2: n=5 d=2 p_A=2/5   -> O += 1, E += 0.8, V += 2*0.4*0.6*(3/4)
    #   t=4: n=1 d=1 p_A=0     -> O += 0, E += 0,   V += 0 (n == d)
    expected_e = 0.5 + 0.8
    expected_v = 0.25 + 0.36
    expected_chi = (2.0 - expected_e) ** 2 / expected_v
    assert result["observed"]["A"] == pytest.approx(2.0)
    assert result["expected"]["A"] == pytest.approx(expected_e)
    assert result["statistic"] == pytest.approx(expected_chi)
    assert result["df"] == 1
    assert result["pval"] == pytest.approx(stats.chi2.sf(expected_chi, 1))
    assert result["groups"] == ["A", "B"]
    assert result["events_by_group"] == {"A": 2, "B": 2}


def test_logrank_fleming_harrington_00_equals_logrank():
    times, events, groups = _two_group_data()
    standard = logrank_test(times, events, groups)
    fh = logrank_test(times, events, groups, weight="fleming_harrington", fh_q=0.0, fh_p=0.0)
    assert fh["statistic"] == pytest.approx(standard["statistic"])
    assert fh["weight_parameters"] == {"q": 0.0, "p": 0.0}


@pytest.mark.parametrize("weight", ["gehan", "tarone_ware", "peto", "fleming_harrington"])
def test_logrank_weighted_variants(weight):
    times, events, groups = _two_group_data()
    result = logrank_test(times, events, groups, weight=weight, fh_q=1.0, fh_p=1.0)
    assert math.isfinite(result["statistic"])
    assert result["statistic"] >= 0.0
    assert 0.0 <= result["pval"] <= 1.0
    assert result["weight"] == weight


def test_logrank_three_groups():
    times = [1.0, 2.0, 3.0, 2.0, 4.0, 5.0, 1.5, 3.5, 6.0]
    events = [1, 1, 0, 1, 1, 0, 1, 1, 1]
    groups = ["A", "A", "A", "B", "B", "B", "C", "C", "C"]
    result = logrank_test(times, events, groups)
    assert result["df"] == 2
    assert len(result["groups"]) == 3
    assert result["statistic"] >= 0.0
    assert 0.0 <= result["pval"] <= 1.0


def test_logrank_stratified():
    times, events, groups = _two_group_data()
    unstratified = logrank_test(times, events, groups)
    one_stratum = logrank_test(times, events, groups, strata=["s"] * len(times))
    assert one_stratum["statistic"] == pytest.approx(unstratified["statistic"])
    assert one_stratum["n_strata"] == 1

    # Strata that contain a single group leave nothing to compare: O == E.
    separated = logrank_test(times, events, groups, strata=["s1", "s1", "s1", "s2", "s2", "s2"])
    assert separated["stratified"] is True
    assert separated["n_strata"] == 2
    assert separated["statistic"] == pytest.approx(0.0)
    assert separated["pval"] == pytest.approx(1.0)


def test_logrank_matches_cox_score_test():
    # Without tied event times the log-rank statistic equals the Cox score
    # test for a binary group covariate (Breslow).
    times = [1.0, 3.0, 5.0, 2.0, 4.0, 6.0]
    events = [1, 1, 0, 1, 0, 1]
    groups = ["A", "A", "A", "B", "B", "B"]
    logrank = logrank_test(times, events, groups)
    indicator = [1.0 if group == "A" else 0.0 for group in groups]
    fit = cox_ph(times, events, {"group": indicator}, ties="breslow")
    assert fit["score"]["statistic"] == pytest.approx(logrank["statistic"], rel=1e-9)
    assert fit["score"]["df"] == logrank["df"]


def test_logrank_validation():
    times, events, groups = _two_group_data()
    with pytest.raises(ValueError, match="at least two groups"):
        logrank_test(times, events, ["A"] * len(times))
    with pytest.raises(ValueError, match="Unknown log-rank weight"):
        logrank_test(times, events, groups, weight="bogus")
    with pytest.raises(ValueError, match="non-negative"):
        logrank_test(times, events, groups, weight="fleming_harrington", fh_q=-1)


def test_pairwise_logrank_and_benjamini_hochberg():
    times = [1.0, 2.0, 3.0, 2.0, 4.0, 5.0, 1.5, 3.5, 6.0]
    events = [1, 1, 0, 1, 1, 0, 1, 1, 1]
    groups = ["A", "A", "A", "B", "B", "B", "C", "C", "C"]
    pairs = pairwise_logrank(times, events, groups)
    assert len(pairs) == 3
    raw = [entry["pval"] for entry in pairs]
    adjusted = [entry["p_adjusted"] for entry in pairs]
    assert adjusted == pytest.approx(benjamini_hochberg(raw))
    assert all(value >= p for value, p in zip(adjusted, raw, strict=True))
    assert all(value <= 1.0 for value in adjusted)

    assert benjamini_hochberg([0.01, 0.04, 0.03, 0.002]) == pytest.approx([0.02, 0.04, 0.04, 0.008])
    assert benjamini_hochberg([]) == []
    with pytest.raises(ValueError, match="between 0 and 1"):
        benjamini_hochberg([0.5, 1.5])


def test_logrank_power_and_sample_size():
    assert required_events(0.5) == 66
    assert logrank_power(66, 0.5) == pytest.approx(0.8, abs=0.01)
    assert required_sample_size(66, probability_event=0.5) == 132
    assert required_events(2.0) == required_events(0.5)
    assert required_events(0.5, allocation=0.3) > required_events(0.5)
    with pytest.raises(ValueError, match="differ from 1"):
        required_events(1.0)
    with pytest.raises(ValueError, match="n_events"):
        logrank_power(0, 0.5)
    with pytest.raises(ValueError, match="probability_event"):
        required_sample_size(10, probability_event=0.0)


# ── Cox proportional hazards ───────────────────────────────────────────


def test_cox_matches_independent_optimization():
    times = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
    events = np.array([1, 1, 1, 0, 1, 0, 1, 1], dtype=bool)
    x = np.array([0.1, -0.4, 0.8, 1.2, -0.9, 0.3, 0.5, -0.2])

    def neg_ll(beta):
        eta = x * beta[0]
        value = float(eta[events].sum())
        for event_time in np.unique(times[events]):
            risk = times >= event_time
            deaths = int(np.sum(events & (times == event_time)))
            value -= deaths * math.log(float(np.exp(eta[risk]).sum()))
        return -value

    def neg_gradient(beta):
        eta = x * beta[0]
        weights = np.exp(eta)
        value = float(x[events].sum())
        for event_time in np.unique(times[events]):
            risk = times >= event_time
            deaths = int(np.sum(events & (times == event_time)))
            value -= deaths * float((weights[risk] * x[risk]).sum() / weights[risk].sum())
        return -value

    optimum = optimize.minimize(neg_ll, [0.0], jac=lambda beta: [neg_gradient(beta)], method="BFGS")
    assert optimum.success
    beta_reference = float(optimum.x[0])
    observed_information = float(optimize.approx_fprime(optimum.x, neg_gradient, 1e-6)[0])
    se_reference = math.sqrt(1.0 / observed_information)

    fit = cox_ph(times, events, {"x": x}, ties="breslow")
    coefficient = fit["coefficients"][0]
    assert coefficient["coef"] == pytest.approx(beta_reference, rel=1e-5)
    assert coefficient["se"] == pytest.approx(se_reference, rel=1e-4)
    assert coefficient["hazard_ratio"] == pytest.approx(math.exp(beta_reference))
    assert fit["converged"] is True
    assert fit["iterations"] >= 1


def test_cox_efron_equals_breslow_without_ties():
    times = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    events = [1, 1, 1, 0, 1, 0, 1, 1]
    covariates = {"x": [0.1, -0.4, 0.8, 1.2, -0.9, 0.3, 0.5, -0.2]}
    efron = cox_ph(times, events, covariates, ties="efron")
    breslow = cox_ph(times, events, covariates, ties="breslow")
    assert efron["log_likelihood"] == pytest.approx(breslow["log_likelihood"], rel=1e-10)
    assert efron["coefficients"][0]["coef"] == pytest.approx(
        breslow["coefficients"][0]["coef"], rel=1e-10
    )
    assert efron["coefficients"][0]["se"] == pytest.approx(
        breslow["coefficients"][0]["se"], rel=1e-10
    )


def test_cox_ties_efron_likelihood_above_breslow():
    times = [1.0, 2.0, 2.0, 3.0, 3.0, 3.0, 5.0, 6.0]
    events = [1, 1, 1, 1, 0, 1, 1, 0]
    covariates = {"x": [0.2, -0.5, 0.9, 1.1, -0.3, 0.4, -0.8, 0.6]}
    efron = cox_ph(times, events, covariates, ties="efron")
    breslow = cox_ph(times, events, covariates, ties="breslow")
    # The Efron correction subtracts less log-risk mass than Breslow.
    assert efron["log_likelihood"] >= breslow["log_likelihood"] - 1e-12
    assert efron["coefficients"][0]["coef"] != pytest.approx(breslow["coefficients"][0]["coef"])


def test_cox_recovers_known_effect():
    rng = np.random.default_rng(2024)
    n = 400
    x = rng.normal(size=n)
    true_beta = 0.7
    event_time = rng.exponential(scale=1.0 / (0.15 * np.exp(true_beta * x)))
    censor_time = rng.uniform(0.0, 12.0, size=n)
    observed = np.minimum(event_time, censor_time)
    event = event_time <= censor_time
    fit = cox_ph(observed, event, {"x": x})
    coefficient = fit["coefficients"][0]
    assert coefficient["coef"] == pytest.approx(true_beta, abs=0.2)
    assert coefficient["ci_lower"] < math.exp(true_beta) < coefficient["ci_upper"]
    assert coefficient["pval"] < 0.01
    assert 0.0 <= fit["concordance"] <= 1.0


def test_cox_global_tests_are_consistent():
    rng = np.random.default_rng(11)
    n = 120
    x = rng.normal(size=n)
    event_time = rng.exponential(scale=1.0 / (0.1 * np.exp(0.5 * x)))
    censor_time = rng.uniform(0.0, 15.0, size=n)
    observed = np.minimum(event_time, censor_time)
    event = event_time <= censor_time
    fit = cox_ph(observed, event, {"x": x})
    statistics = [
        fit["likelihood_ratio"]["statistic"],
        fit["wald"]["statistic"],
        fit["score"]["statistic"],
    ]
    assert all(math.isfinite(value) and value > 0 for value in statistics)
    assert fit["likelihood_ratio"]["pval"] == pytest.approx(fit["wald"]["pval"], abs=0.05)
    assert all(test["df"] == 1 for test in (fit["likelihood_ratio"], fit["wald"], fit["score"]))


def test_cox_baseline_and_prediction():
    fit = cox_ph(
        [2.0, 4.0, 5.0, 6.0, 8.0, 9.0],
        [1, 1, 0, 1, 1, 0],
        {"x": [0.5, -0.2, 1.0, -0.7, 0.3, 0.9]},
    )
    baseline = fit["baseline"]
    assert len(baseline) == fit["n_events"]
    hazards = [point["cumulative_hazard"] for point in baseline]
    survivals = [point["survival"] for point in baseline]
    assert hazards == sorted(hazards)
    assert survivals == sorted(survivals, reverse=True)
    for point in baseline:
        assert point["survival"] == pytest.approx(math.exp(-point["cumulative_hazard"]))

    means = {entry["name"]: entry["mean"] for entry in fit["scaling"]}
    predicted = predict_survival(fit, means, [point["time"] for point in baseline])
    assert predicted == pytest.approx(survivals)
    assert predict_survival(fit, means, [0.0]) == [pytest.approx(1.0)]

    higher = {name: value + 1.0 for name, value in means.items()}
    coefficient = fit["coefficients"][0]["coef"]
    # S(t | x + 1) = S0(t) ** exp(coef) exactly.
    assert predict_survival(fit, higher, [baseline[-1]["time"]])[0] == pytest.approx(
        survivals[-1] ** math.exp(coefficient)
    )

    with pytest.raises(ValueError, match="Unknown covariates"):
        predict_survival(fit, {"x": 1.0, "y": 2.0}, [1.0])
    with pytest.raises(ValueError, match="Missing covariates"):
        predict_survival(fit, {}, [1.0])

    without_baseline = cox_ph(
        [2.0, 4.0, 5.0, 6.0, 8.0, 9.0],
        [1, 1, 0, 1, 1, 0],
        {"x": [0.5, -0.2, 1.0, -0.7, 0.3, 0.9]},
        include_baseline=False,
    )
    assert "baseline" not in without_baseline
    with pytest.raises(ValueError, match="no baseline"):
        predict_survival(without_baseline, {"x": 0.0}, [1.0])


def test_concordance_index():
    times = [1.0, 2.0, 3.0]
    events = [1, 1, 1]
    assert concordance_index(times, events, [3.0, 2.0, 1.0]) == pytest.approx(1.0)
    assert concordance_index(times, events, [1.0, 2.0, 3.0]) == pytest.approx(0.0)
    assert concordance_index(times, events, [1.0, 1.0, 1.0]) == pytest.approx(0.5)
    assert concordance_index(times, [0, 0, 0], [1.0, 2.0, 3.0]) is None


def test_cox_validation():
    times = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    events = [1, 1, 0, 1, 1, 0]
    with pytest.raises(ValueError, match="constant"):
        cox_ph(times, events, {"x": [1.0] * 6})
    with pytest.raises(ValueError, match="not enough"):
        cox_ph(
            times,
            [1, 0, 0, 1, 0, 0],
            {"a": [1.0, 2.0] * 3, "b": [2.0, 1.0] * 3, "c": list(range(6))},
        )
    with pytest.raises(ValueError, match="singular|collinear"):
        cox_ph(
            times,
            events,
            {"a": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], "b": [2.0, 4.0, 6.0, 8.0, 10.0, 12.0]},
        )
    with pytest.raises(ValueError, match="Unknown tie method"):
        cox_ph(times, events, {"x": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}, ties="exact")


def test_schoenfeld_residuals():
    times = [1.0, 2.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    events = [1, 1, 1, 0, 1, 1, 0]
    covariates = {"x": [0.5, -0.3, 0.8, 1.1, -0.7, 0.2, 0.9]}
    rows = schoenfeld_residuals(times, events, covariates)
    assert len(rows) == len(np.unique(np.asarray(times)[np.asarray(events, dtype=bool)]))
    for row in rows:
        assert set(row["residuals"]) == {"x"}
        assert row["n_events"] >= 1
    totals = {name: sum(row["residuals"][name] for row in rows) for name in ("x",)}
    # At the maximum partial likelihood the score, and therefore the sum of
    # Schoenfeld residuals, is zero.
    assert totals["x"] == pytest.approx(0.0, abs=1e-6)


def test_proportional_hazards_test_structure_and_detection():
    rng = np.random.default_rng(7)
    n = 120
    group = np.array([0] * (n // 2) + [1] * (n // 2))
    uniforms = rng.uniform(size=n)
    # Crossing hazards: Weibull shape < 1 for group 0, > 1 for group 1.
    times = np.where(group == 0, (-np.log(uniforms)) ** (1 / 0.5), (-np.log(uniforms)) ** (1 / 3.0))
    result = proportional_hazards_test(times, np.ones(n, dtype=bool), {"group": group})
    assert len(result["per_covariate"]) == 1
    assert result["per_covariate"][0]["name"] == "group"
    assert 0.0 <= result["per_covariate"][0]["pval"] <= 1.0
    assert result["global_test"]["df"] == 1
    assert result["global_test"]["pval"] < 0.01


def test_proportional_hazards_test_does_not_flag_proportional_data():
    rng = np.random.default_rng(2024)
    n = 400
    x = rng.normal(size=n)
    event_time = rng.exponential(scale=1.0 / (0.15 * np.exp(0.7 * x)))
    censor_time = rng.uniform(0.0, 12.0, size=n)
    observed = np.minimum(event_time, censor_time)
    event = event_time <= censor_time
    result = proportional_hazards_test(observed, event, {"x": x})
    assert result["global_test"]["pval"] > 0.05


# ── Orchestration, IO and CLI ───────────────────────────────────────────


def test_run_survival_analysis_end_to_end():
    report = run_survival_analysis(RECORDS, tau=8.0)
    assert report["status"] == "ready"
    assert json.dumps(report)  # fully JSON serializable
    for key in (
        "dataset",
        "kaplan_meier",
        "logrank",
        "pairwise",
        "cox",
        "ph_test",
        "summary",
    ):
        assert key in report
    assert set(report["kaplan_meier"]["by_group"]) == {"A", "B"}
    assert report["logrank"]["df"] == 1
    assert report["cox"]["n_covariates"] == 1
    assert report["summary"]["notes"]
    assert report["summary"]["median_survival"]["overall"] is not None
    assert report == run_survival_analysis(RECORDS, tau=8.0)


def test_run_survival_analysis_without_covariates():
    records = [
        {"time": 1, "event": 1, "group": "A"},
        {"time": 2, "event": 0, "group": "B"},
        {"time": 3, "event": 1, "group": "A"},
        {"time": 4, "event": 1, "group": "B"},
    ]
    report = run_survival_analysis(records)
    assert report["cox"]["status"] == "skipped"
    assert "ph_test" not in report
    assert report["dataset"]["covariates"] == []


def test_run_survival_analysis_no_events():
    records = [
        {"time": 1, "event": 0, "group": "A"},
        {"time": 2, "event": 0, "group": "B"},
    ]
    report = run_survival_analysis(records)
    assert report["status"] == "insufficient_data"
    assert report["kaplan_meier"]["overall"]["median_survival"] is None
    assert "cox" not in report
    assert report["summary"]["notes"]


def test_run_survival_analysis_strata():
    records = [
        {"time": 1, "event": 1, "group": "A", "centre": "north"},
        {"time": 2, "event": 1, "group": "B", "centre": "north"},
        {"time": 3, "event": 1, "group": "A", "centre": "south"},
        {"time": 4, "event": 1, "group": "B", "centre": "south"},
    ]
    report = run_survival_analysis(records, strata="centre")
    assert report["logrank"]["stratified"] is True
    assert report["logrank"]["n_strata"] == 2
    with pytest.raises(ValueError, match="stratum column"):
        run_survival_analysis(
            [{"time": 1, "event": 1, "group": "A", "centre": ""}],
            strata="centre",
        )


def test_load_survival_data_formats(tmp_path):
    csv_path = tmp_path / "subjects.csv"
    csv_path.write_text("time,event,group\n1,1,A\n2,0,B\n", encoding="utf-8")
    rows = load_survival_data(csv_path)
    assert len(rows) == 2
    assert rows[0]["group"] == "A"

    tsv_path = tmp_path / "subjects.tsv"
    tsv_path.write_text("time\tevent\n1\t1\n", encoding="utf-8")
    assert load_survival_data(tsv_path)[0]["event"] == "1"

    json_path = tmp_path / "subjects.json"
    json_path.write_text(json.dumps([{"time": 1, "event": 1}]), encoding="utf-8")
    assert load_survival_data(json_path) == [{"time": 1, "event": 1}]

    wrapped_path = tmp_path / "wrapped.json"
    wrapped_path.write_text(json.dumps({"subjects": [{"time": 2, "event": 0}]}), encoding="utf-8")
    assert load_survival_data(wrapped_path) == [{"time": 2, "event": 0}]

    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps({"other": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="must be a list"):
        load_survival_data(bad_path)

    unsupported = tmp_path / "data.parquet"
    unsupported.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        load_survival_data(unsupported)


def test_write_json_creates_parent_directories(tmp_path):
    destination = tmp_path / "nested" / "report.json"
    written = write_json({"value": np.float64(1.5), "array": np.array([1, 2])}, destination)
    assert written == destination
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload == {"value": 1.5, "array": [1, 2]}


def test_render_markdown():
    report = run_survival_analysis(RECORDS, tau=8.0)
    markdown = render_markdown(report)
    assert markdown.startswith("# Survival analysis report")
    for section in (
        "## Kaplan-Meier",
        "## Log-rank test",
        "## Cox proportional hazards",
        "## Proportional hazards check",
        "## Notes",
    ):
        assert section in markdown
    assert "| group | n | events | median survival | RMST |" in markdown


def test_cli_writes_json_and_markdown(tmp_path):
    csv_path = tmp_path / "subjects.csv"
    csv_path.write_text(
        "time,event,group,age\n"
        "5,1,A,40\n"
        "6,1,A,52\n"
        "6,0,A,61\n"
        "2,1,B,70\n"
        "4,1,B,55\n"
        "4,0,B,63\n"
        "8,1,B,48\n"
        "9,0,A,49\n"
        "3,1,A,58\n"
        "7,1,B,51\n",
        encoding="utf-8",
    )
    json_output = tmp_path / "report.json"
    assert (
        survival_main(
            [
                "--input",
                str(csv_path),
                "--output",
                str(json_output),
                "--tau",
                "8",
            ]
        )
        == 0
    )
    payload = json.loads(json_output.read_text(encoding="utf-8"))
    assert payload["status"] == "ready"
    assert payload["dataset"]["n"] == 10

    markdown_output = tmp_path / "report.md"
    assert (
        survival_main(
            [
                "--input",
                str(csv_path),
                "--format",
                "markdown",
                "--output",
                str(markdown_output),
                "--no-ph-test",
            ]
        )
        == 0
    )
    assert markdown_output.read_text(encoding="utf-8").startswith("# Survival analysis report")


def test_cli_returns_nonzero_without_events(tmp_path):
    csv_path = tmp_path / "censored.csv"
    csv_path.write_text("time,event,group\n1,0,A\n2,0,B\n", encoding="utf-8")
    assert survival_main(["--input", str(csv_path)]) == 1
