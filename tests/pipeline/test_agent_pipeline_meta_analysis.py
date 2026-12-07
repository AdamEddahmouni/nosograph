"""Tests for the meta-analysis pipeline package."""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest
from scipy import stats

from med_research.pipeline.meta_analysis.__main__ import main as meta_main
from med_research.pipeline.meta_analysis.bias import (
    begg_test,
    egger_test,
    fail_safe_n,
    pet_peese,
    trim_and_fill,
)
from med_research.pipeline.meta_analysis.data import (
    prepare_studies,
    summarize_studies,
    to_records,
)
from med_research.pipeline.meta_analysis.effects import (
    back_transform,
    effect_from_2x2,
    effect_from_continuous,
    effect_from_correlation,
    effect_from_proportion,
)
from med_research.pipeline.meta_analysis.engine import run_meta_analysis
from med_research.pipeline.meta_analysis.estimators import (
    estimate_tau2,
    fixed_effect,
    heterogeneity,
    prediction_interval,
    random_effects,
    tau2_dersimonian_laird,
    tau2_ml,
    tau2_paule_mandel,
    tau2_reml,
)
from med_research.pipeline.meta_analysis.io import load_meta_data, write_json
from med_research.pipeline.meta_analysis.moderators import meta_regression, subgroup_analysis
from med_research.pipeline.meta_analysis.report import render_markdown, write_markdown
from med_research.pipeline.meta_analysis.sensitivity import (
    influence_diagnostics,
    leave_one_out,
)

Y = np.array([0.2, 0.5, -0.1, 0.8, 0.35, 0.1, 0.6])
V = np.array([0.04, 0.09, 0.05, 0.16, 0.07, 0.03, 0.1])


def _records(y: np.ndarray = Y, v: np.ndarray = V, **extra: Any) -> list[dict[str, Any]]:
    return [
        {
            "study": f"S{index + 1}",
            "effect": float(y[index]),
            "se": float(np.sqrt(v[index])),
            **extra,
        }
        for index in range(len(y))
    ]


def _fe(y: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    w = 1 / v
    return float(np.sum(w * y) / np.sum(w)), float(np.sqrt(1 / np.sum(w)))


def _q(y: np.ndarray, v: np.ndarray) -> float:
    w = 1 / v
    mu = np.sum(w * y) / np.sum(w)
    return float(np.sum(w * (y - mu) ** 2))


# ── Data model ──────────────────────────────────────────────────────────


def test_prepare_studies_parses_and_defaults():
    records = [
        {"effect": "0.5", "se": "0.2", "group": "A", "age": "40"},
        {"effect": 0.1, "variance": 0.04, "study": "named", "age": 52},
        {"effect": -0.3, "se": 0.3, "group": " ", "age": 61},
    ]
    studies = prepare_studies(records, moderators=["age"])
    assert [study.study for study in studies] == ["study_1", "named", "study_3"]
    assert [study.group for study in studies] == ["A", "all", "all"]
    assert studies[0].effect == 0.5
    assert studies[1].se == pytest.approx(0.2)
    assert studies[2].variance == pytest.approx(0.09)
    assert studies[1].moderators == {"age": 52.0}


def test_prepare_studies_explicit_columns():
    records = [
        {"name": "P1", "yi": 1.0, "sigma": 0.5, "arm": "x", "weight_kg": 70},
        {"name": "P2", "yi": 2.0, "sigma": 0.25, "arm": "y", "weight_kg": 80},
    ]
    studies = prepare_studies(
        records,
        effect="yi",
        se="sigma",
        study="name",
        group="arm",
        moderators=["weight_kg"],
    )
    assert [study.study for study in studies] == ["P1", "P2"]
    assert [study.group for study in studies] == ["x", "y"]
    assert studies[1].moderators["weight_kg"] == 80.0


@pytest.mark.parametrize(
    ("records", "kwargs", "match"),
    [
        ([], {}, "at least one"),
        ([{"se": 0.1}], {}, "missing"),
        ([{"effect": 1.0}], {}, "missing standard error"),
        ([{"effect": "abc", "se": 0.1}], {}, "not numeric"),
        ([{"effect": float("nan"), "se": 0.1}], {}, "finite"),
        ([{"effect": 1.0, "se": 0.0}], {}, "positive"),
        ([{"effect": 1.0, "se": -1.0}], {}, "positive"),
        ([{"effect": 1.0, "variance": 0.0}], {}, "positive"),
        ([{"effect": True, "se": 0.1}], {}, "boolean"),
        ([{"effect": 1.0, "se": 0.1, "age": "old"}], {"moderators": ["age"]}, "not numeric"),
    ],
)
def test_prepare_studies_rejects_invalid_records(records, kwargs, match):
    with pytest.raises(ValueError, match=match):
        prepare_studies(records, **kwargs)


def test_summarize_studies():
    studies = prepare_studies(_records())
    summary = summarize_studies(studies)
    assert summary["k"] == 7
    assert summary["groups"] == {"all": 7}
    assert summary["moderators"] == []
    assert summary["effect"]["min"] == pytest.approx(-0.1)
    assert summary["effect"]["max"] == pytest.approx(0.8)
    assert summary["effect"]["mean"] == pytest.approx(float(np.mean(Y)))
    assert summary["se"]["median"] == pytest.approx(float(np.median(np.sqrt(V))))


def test_to_records_round_trips():
    studies = prepare_studies(_records())
    round_trip = prepare_studies(to_records(studies))
    assert round_trip == studies


# ── Effect sizes ────────────────────────────────────────────────────────


def test_effect_from_2x2_odds_ratio():
    result = effect_from_2x2(10, 100, 20, 100, measure="OR")
    expected_log_or = math.log((10 * 80) / (90 * 20))
    expected_var = 1 / 10 + 1 / 90 + 1 / 20 + 1 / 80
    assert result["measure"] == "or"
    assert result["scale"] == "log"
    assert result["effect"] == pytest.approx(expected_log_or)
    assert result["variance"] == pytest.approx(expected_var)
    assert result["se"] == pytest.approx(math.sqrt(expected_var))
    assert result["corrected"] is False


def test_effect_from_2x2_risk_ratio_and_difference():
    rr = effect_from_2x2(10, 100, 20, 100, measure="rr")
    assert rr["effect"] == pytest.approx(math.log(0.5))
    assert rr["variance"] == pytest.approx(1 / 10 - 1 / 100 + 1 / 20 - 1 / 100)
    rd = effect_from_2x2(10, 100, 20, 100, measure="rd")
    assert rd["effect"] == pytest.approx(-0.1)
    assert rd["variance"] == pytest.approx(0.1 * 0.9 / 100 + 0.2 * 0.8 / 100)


def test_effect_from_2x2_zero_cell_correction():
    result = effect_from_2x2(0, 100, 20, 100, measure="OR")
    assert result["corrected"] is True
    expected = math.log((0.5 * 80.5) / (100.5 * 20.5))
    assert result["effect"] == pytest.approx(expected)
    with pytest.raises(ValueError, match="correction"):
        effect_from_2x2(0, 100, 20, 100, measure="OR", correction=0.0)


@pytest.mark.parametrize(
    ("args", "kwargs", "match"),
    [
        ((1, 0, 1, 10), {}, "positive"),
        ((11, 10, 1, 10), {}, "exceed"),
        ((-1, 10, 1, 10), {}, "non-negative"),
        ((1, 10, 1, 10), {"measure": "hr"}, "Unsupported"),
    ],
)
def test_effect_from_2x2_rejects_invalid(args, kwargs, match):
    with pytest.raises(ValueError, match=match):
        effect_from_2x2(*args, **kwargs)


def test_effect_from_continuous_mean_difference():
    result = effect_from_continuous(10.0, 2.0, 20, 9.0, 2.5, 25, measure="MD")
    assert result["effect"] == pytest.approx(1.0)
    assert result["variance"] == pytest.approx(4 / 20 + 6.25 / 25)


def test_effect_from_continuous_hedges_g():
    result = effect_from_continuous(10.0, 2.0, 20, 9.0, 2.5, 25, measure="SMD")
    df = 43.0
    pooled = math.sqrt((19 * 4 + 24 * 6.25) / df)
    d = 1.0 / pooled
    j = 1 - 3 / (4 * 45 - 9)
    g = j * d
    expected_var = 45 / (20 * 25) + g**2 / (2 * 45)
    assert result["effect"] == pytest.approx(g)
    assert result["variance"] == pytest.approx(expected_var)


def test_effect_from_correlation_fisher_z():
    result = effect_from_correlation(0.5, 28)
    assert result["effect"] == pytest.approx(math.atanh(0.5))
    assert result["se"] == pytest.approx(0.2)
    with pytest.raises(ValueError, match="strictly between"):
        effect_from_correlation(1.0, 20)
    with pytest.raises(ValueError, match="exceed 3"):
        effect_from_correlation(0.2, 3)


def test_effect_from_proportion_logit_and_ft():
    logit = effect_from_proportion(5, 20)
    assert logit["effect"] == pytest.approx(math.log(0.25 / 0.75))
    assert logit["variance"] == pytest.approx(1 / 5 + 1 / 15)
    assert logit["corrected"] is False

    corrected = effect_from_proportion(0, 10)
    assert corrected["corrected"] is True
    assert corrected["effect"] == pytest.approx(math.log((0.5 / 11) / (1 - 0.5 / 11)))
    assert corrected["variance"] == pytest.approx(1 / 0.5 + 1 / 10.5)

    ft = effect_from_proportion(3, 15, measure="ft")
    expected = math.asin(math.sqrt(3 / 16)) + math.asin(math.sqrt(4 / 16))
    assert ft["effect"] == pytest.approx(expected)
    assert ft["variance"] == pytest.approx(1 / 15.5)


def test_back_transform():
    assert back_transform(0.5, "OR") == pytest.approx(math.exp(0.5))
    assert back_transform(0.5, "logit") == pytest.approx(math.exp(0.5))
    assert back_transform(0.5, "z") == pytest.approx(math.tanh(0.5))
    assert back_transform(0.5, "md") == pytest.approx(0.5)


# ── Fixed effect and heterogeneity ─────────────────────────────────────


def test_fixed_effect_matches_manual():
    result = fixed_effect(Y, V)
    estimate, se = _fe(Y, V)
    assert result["estimate"] == pytest.approx(estimate)
    assert result["se"] == pytest.approx(se)
    assert result["pval"] == pytest.approx(2 * stats.norm.sf(abs(estimate / se)))
    assert result["ci_lower"] == pytest.approx(estimate - 1.959963984540054 * se)


@pytest.mark.parametrize(
    ("y", "v", "match"),
    [
        ([], [], "at least one"),
        ([1.0], [1.0, 2.0], "same length"),
        ([1.0, float("nan")], [1.0, 1.0], "finite"),
        ([1.0, 2.0], [1.0, 0.0], "positive"),
        ([1.0, 2.0], [1.0, float("inf")], "finite"),
    ],
)
def test_fixed_effect_rejects_invalid(y, v, match):
    with pytest.raises(ValueError, match=match):
        fixed_effect(y, v)


def test_heterogeneity_matches_manual():
    result = heterogeneity(Y, V)
    q = _q(Y, V)
    df = len(Y) - 1
    assert result["q"] == pytest.approx(q)
    assert result["df"] == df
    assert result["pval"] == pytest.approx(float(stats.chi2.sf(q, df)))
    assert result["i_squared"] == pytest.approx(max(0.0, (q - df) / q))
    assert result["h_squared"] == pytest.approx(q / df)
    lower = max(0.0, (q - stats.chi2.ppf(0.975, df)) / q)
    upper = max(0.0, min(1.0, (q - stats.chi2.ppf(0.025, df)) / q))
    assert result["i_squared_ci_lower"] == pytest.approx(lower)
    assert result["i_squared_ci_upper"] == pytest.approx(upper)


def test_heterogeneity_requires_two_studies():
    with pytest.raises(ValueError, match="at least two"):
        heterogeneity([1.0], [1.0])


# ── Between-study variance estimators ──────────────────────────────────


def test_tau2_dersimonian_laird_matches_manual():
    w = 1 / V
    q = _q(Y, V)
    expected = max(0.0, (q - (len(Y) - 1)) / (np.sum(w) - np.sum(w**2) / np.sum(w)))
    assert tau2_dersimonian_laird(Y, V) == pytest.approx(expected)


def test_tau2_paule_mandel_solves_q_equals_df():
    tau2 = tau2_paule_mandel(Y, V)
    w = 1 / (V + tau2)
    mu = np.sum(w * Y) / np.sum(w)
    assert float(np.sum(w * (Y - mu) ** 2)) == pytest.approx(len(Y) - 1)


def _ml_objective(tau2: float, y: np.ndarray, v: np.ndarray) -> float:
    w = 1 / (v + tau2)
    mu = np.sum(w * y) / np.sum(w)
    return 0.5 * (float(np.sum(np.log(v + tau2))) + float(np.sum(w * (y - mu) ** 2)))


def _reml_objective(tau2: float, y: np.ndarray, v: np.ndarray) -> float:
    w = 1 / (v + tau2)
    mu = np.sum(w * y) / np.sum(w)
    return 0.5 * (
        float(np.sum(np.log(v + tau2)))
        + math.log(float(np.sum(w)))
        + float(np.sum(w * (y - mu) ** 2))
    )


def test_tau2_ml_and_reml_match_bruteforce_likelihood():
    grid = np.linspace(0.0, 0.5, 200001)
    ml_grid = min(grid, key=lambda tau2: _ml_objective(float(tau2), Y, V))
    reml_grid = min(grid, key=lambda tau2: _reml_objective(float(tau2), Y, V))
    assert tau2_ml(Y, V) == pytest.approx(ml_grid, abs=1e-3)
    assert tau2_reml(Y, V) == pytest.approx(reml_grid, abs=1e-3)


def test_estimate_tau2_dispatch():
    for method in ("dl", "pm", "ml", "reml"):
        assert estimate_tau2(Y, V, method=method) >= 0.0
    assert estimate_tau2(Y, V, method="DL") == pytest.approx(tau2_dersimonian_laird(Y, V))
    with pytest.raises(ValueError, match="Unknown"):
        estimate_tau2(Y, V, method="nope")


def test_tau2_is_zero_without_heterogeneity():
    y = [1.0, 1.0, 1.0, 1.0]
    v = [0.5, 0.5, 0.5, 0.5]
    for method in ("dl", "pm", "ml", "reml"):
        assert estimate_tau2(y, v, method=method) == pytest.approx(0.0, abs=1e-8)


# ── Random effects, HKSJ and prediction interval ──────────────────────


def test_random_effects_matches_manual():
    tau2 = tau2_reml(Y, V)
    w = 1 / (V + tau2)
    estimate = float(np.sum(w * Y) / np.sum(w))
    se = math.sqrt(1 / np.sum(w))
    result = random_effects(Y, V, tau2_method="reml", hksj=False)
    assert result["estimate"] == pytest.approx(estimate)
    assert result["se"] == pytest.approx(se)
    assert result["ci_method"] == "wald"
    assert result["tau2"] == pytest.approx(tau2)
    assert result["ci_lower"] == pytest.approx(estimate - stats.norm.ppf(0.975) * se)


def test_random_effects_hksj_matches_manual():
    tau2 = tau2_reml(Y, V)
    w = 1 / (V + tau2)
    estimate = float(np.sum(w * Y) / np.sum(w))
    k = len(Y)
    se_hk = math.sqrt(float(np.sum(w * (Y - estimate) ** 2)) / ((k - 1) * np.sum(w)))
    result = random_effects(Y, V, tau2_method="reml", hksj=True)
    assert result["ci_method"] == "hksj"
    assert result["se"] == pytest.approx(se_hk)
    assert result["df"] == k - 1
    assert result["pval"] == pytest.approx(2 * stats.t.sf(abs(estimate / se_hk), k - 1))
    t_crit = stats.t.ppf(0.975, k - 1)
    assert result["ci_lower"] == pytest.approx(estimate - t_crit * se_hk)


def test_prediction_interval_matches_manual():
    random = random_effects(Y, V, hksj=True)
    result = prediction_interval(random["estimate"], random["se"], random["tau2"], len(Y))
    assert result["available"] is True
    half = stats.t.ppf(0.975, len(Y) - 2) * math.sqrt(random["tau2"] + random["se"] ** 2)
    assert result["lower"] == pytest.approx(random["estimate"] - half)
    assert result["upper"] == pytest.approx(random["estimate"] + half)
    assert prediction_interval(0.0, 0.1, 0.0, 2) == {
        "available": False,
        "reason": "a prediction interval needs at least three studies",
    }


# ── Sensitivity ────────────────────────────────────────────────────────


def test_leave_one_out_matches_direct_reestimate():
    entries = leave_one_out(Y, V, tau2_method="reml", hksj=True)
    assert len(entries) == len(Y)
    for index, entry in enumerate(entries):
        keep = np.ones(len(Y), dtype=bool)
        keep[index] = False
        direct = random_effects(Y[keep], V[keep], tau2_method="reml", hksj=True)
        assert entry["estimate"] == pytest.approx(direct["estimate"])
        assert entry["se"] == pytest.approx(direct["se"])
        assert entry["tau2"] == pytest.approx(direct["tau2"])


def test_leave_one_out_flags_influential_outlier():
    y = [0.5, 0.55, 0.45, 0.5, 0.52, 5.0]
    v = [0.1] * 6
    entries = leave_one_out(y, v)
    flagged = [entry["study"] for entry in entries if entry["influential"]]
    assert "study_6" in flagged


def test_leave_one_out_requires_three_studies():
    assert leave_one_out([1.0, 2.0], [0.1, 0.1]) == []


def test_influence_diagnostics_match_manual():
    entries = influence_diagnostics(Y, V, tau2_method="reml")
    tau2 = tau2_reml(Y, V)
    w = 1 / (V + tau2)
    mu = float(np.sum(w * Y) / np.sum(w))
    assert sum(entry["hat"] for entry in entries) == pytest.approx(1.0)
    for index, entry in enumerate(entries):
        hat = w[index] / np.sum(w)
        assert entry["hat"] == pytest.approx(hat)
        assert entry["residual"] == pytest.approx(Y[index] - mu)
        keep = np.ones(len(Y), dtype=bool)
        keep[index] = False
        mu_minus = float(np.sum(w[keep] * Y[keep]) / np.sum(w[keep]))
        se_minus = math.sqrt(1 / np.sum(w[keep]))
        assert entry["dfbetas"] == pytest.approx((mu - mu_minus) / se_minus)
        expected_cook = (Y[index] - mu) ** 2 * hat / ((V[index] + tau2) * (1 - hat) ** 2)
        assert entry["cook_distance"] == pytest.approx(expected_cook)
    assert influence_diagnostics([1.0, 2.0], [0.1, 0.1]) == []


# ── Publication bias ──────────────────────────────────────────────────


def test_egger_matches_manual_weighted_regression():
    result = egger_test(Y, V)
    se = np.sqrt(V)
    design = np.column_stack([np.ones(len(Y)), se])
    weights = 1 / V
    xtwx = design.T @ (design * weights[:, None])
    beta = np.linalg.solve(xtwx, design.T @ (weights * Y))
    assert result["available"] is True
    assert result["intercept"] == pytest.approx(beta[0])
    assert result["slope"] == pytest.approx(beta[1])
    residuals = Y - design @ beta
    sigma2 = float(np.sum(weights * residuals**2) / (len(Y) - 2))
    covariance = sigma2 * np.linalg.inv(xtwx)
    t_value = beta[0] / math.sqrt(covariance[0, 0])
    assert result["t"] == pytest.approx(t_value)
    assert result["pval"] == pytest.approx(2 * stats.t.sf(abs(t_value), len(Y) - 2))


def test_egger_detects_asymmetry():
    se = np.array([0.05, 0.08, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35])
    y = np.array([0.1, 0.2, 0.25, 0.4, 0.5, 0.65, 0.7, 0.9])
    result = egger_test(y, se**2)
    assert result["available"] is True
    assert result["pval"] < 0.05


def test_egger_requires_three_studies():
    assert egger_test([1.0, 2.0], [0.1, 0.2])["available"] is False


def test_begg_test_detects_monotone_funnel():
    se = np.array([0.05, 0.08, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35])
    y = np.array([0.1, 0.2, 0.25, 0.4, 0.5, 0.65, 0.7, 0.9])
    result = begg_test(y, se**2)
    assert result["available"] is True
    assert result["tau"] > 0.5
    assert result["pval"] < 0.05


def test_begg_test_unavailable_with_constant_variance():
    result = begg_test([1.0, 2.0, 3.0], [0.1, 0.1, 0.1])
    assert result["available"] is False
    assert "varying" in result["reason"]


SYMMETRIC_Y = [-1.0, -0.6, -0.3, -0.1, 0.1, 0.3, 0.6, 1.0]
SYMMETRIC_V = [0.12, 0.1, 0.09, 0.08, 0.08, 0.09, 0.1, 0.12]
ASYMMETRIC_Y = [1.5] * 6 + [0.0, 0.05]
ASYMMETRIC_V = [0.09] * 6 + [0.25, 0.25]


def test_trim_and_fill_symmetric_data_fills_nothing():
    result = trim_and_fill(SYMMETRIC_Y, SYMMETRIC_V)
    assert result["available"] is True
    assert result["n_filled"] == 0


def test_trim_and_fill_asymmetric_data_shifts_estimate():
    raw = random_effects(ASYMMETRIC_Y, ASYMMETRIC_V, hksj=False)["estimate"]
    result = trim_and_fill(ASYMMETRIC_Y, ASYMMETRIC_V)
    assert result["available"] is True
    assert result["n_filled"] >= 1
    assert result["estimate"] < raw


def test_trim_and_fill_edge_cases():
    assert trim_and_fill([1.0, 2.0], [0.1, 0.1])["available"] is False
    with pytest.raises(ValueError, match="side"):
        trim_and_fill(SYMMETRIC_Y, SYMMETRIC_V, side="middle")


def test_pet_peese_rule():
    se = np.array([0.05, 0.08, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35])
    biased = 1.0 + 3.0 * se
    result = pet_peese(biased, se**2)
    assert result["available"] is True
    assert result["pet"]["pval"] < 0.05
    assert result["conditional_method"] == "pet"
    assert result["conditional_estimate"] == pytest.approx(result["pet"]["estimate"])

    clean = np.full(8, 0.0)
    result = pet_peese(clean, se**2)
    assert result["conditional_method"] == "peese"
    assert pet_peese([1.0], [0.1])["available"] is False


def test_fail_safe_n_matches_manual():
    se = np.sqrt(V)
    z_total = float(np.sum(Y / se))
    expected = max(0, int(round((z_total / stats.norm.ppf(0.95)) ** 2 - len(Y))))
    assert fail_safe_n(Y, se) == expected
    assert fail_safe_n([0.0, 0.01], [1.0, 1.0]) == 0
    with pytest.raises(ValueError, match="alpha"):
        fail_safe_n(Y, se, alpha=1.5)


# ── Moderators ────────────────────────────────────────────────────────


def test_subgroup_analysis_decomposition():
    groups = ["a"] * 4 + ["b"] * 3
    result = subgroup_analysis(Y, V, groups)
    assert result["q_total"] == pytest.approx(_q(Y, V))
    assert result["q_between"] == pytest.approx(result["q_total"] - result["q_within"])
    assert result["df_between"] == 1
    assert result["pval"] == pytest.approx(float(stats.chi2.sf(result["q_between"], 1)))
    assert result["groups"]["a"]["k"] == 4
    assert result["groups"]["b"]["k"] == 3
    w = 1 / (V + result["tau2"])
    mask = np.array([group == "a" for group in groups])
    assert result["groups"]["a"]["estimate"] == pytest.approx(
        float(np.sum(w[mask] * Y[mask]) / np.sum(w[mask]))
    )


def test_subgroup_analysis_rejects_invalid():
    with pytest.raises(ValueError, match="one label"):
        subgroup_analysis(Y, V, ["a"])
    with pytest.raises(ValueError, match="two groups"):
        subgroup_analysis(Y, V, ["a"] * len(Y))


def test_meta_regression_matches_weighted_least_squares():
    x = np.array([0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0])
    y = np.array([0.5, 0.6, 0.4, 1.5, 1.6, 1.4, 1.5])
    v = np.array([0.5] * 7)
    result = meta_regression(y, v, {"x": x}, knapp_hartung=False)
    assert result["tau2"] == pytest.approx(0.0, abs=1e-8)
    design = np.column_stack([np.ones(7), x])
    weights = 1 / v
    root_w = np.sqrt(weights)
    expected = np.linalg.lstsq(root_w[:, None] * design, root_w * y, rcond=None)[0]
    intercept = next(c for c in result["coefficients"] if c["name"] == "intercept")
    slope = next(c for c in result["coefficients"] if c["name"] == "x")
    assert intercept["estimate"] == pytest.approx(expected[0])
    assert slope["estimate"] == pytest.approx(expected[1])
    # With a single binary moderator the omnibus test equals Q-between.
    subgroups = subgroup_analysis(
        y, v, ["a" if value == 0 else "b" for value in x], tau2_method="dl"
    )
    assert result["qm"] == pytest.approx(subgroups["q_between"])


def test_meta_regression_knapp_hartung_scaling():
    x = np.linspace(0, 1, len(Y))
    plain = meta_regression(Y, V, {"x": x}, knapp_hartung=False)
    adjusted = meta_regression(Y, V, {"x": x}, knapp_hartung=True)
    assert plain["tau2"] == pytest.approx(adjusted["tau2"])
    scale = math.sqrt(max(adjusted["qe"] / adjusted["qe_df"], 1.0))
    for plain_entry, adjusted_entry in zip(
        plain["coefficients"], adjusted["coefficients"], strict=True
    ):
        assert adjusted_entry["se"] == pytest.approx(plain_entry["se"] * scale)
        assert adjusted_entry["pval"] >= plain_entry["pval"]


def test_meta_regression_rejects_invalid():
    with pytest.raises(ValueError, match="at least one moderator"):
        meta_regression(Y, V, {})
    with pytest.raises(ValueError, match="constant"):
        meta_regression(Y, V, {"x": [1.0] * len(Y)})
    with pytest.raises(ValueError, match="one value per study"):
        meta_regression(Y, V, {"x": [1.0, 2.0]})
    with pytest.raises(ValueError, match="not enough"):
        meta_regression([1.0, 2.0], [0.1, 0.1], {"x": [1.0, 2.0]})


# ── Engine ────────────────────────────────────────────────────────────


def test_run_meta_analysis_full_report():
    records = _records()
    report = run_meta_analysis(records, moderators=[], measure="md")
    assert report["status"] == "ready"
    assert report["dataset"]["k"] == len(Y)
    assert set(report["pooled"]) == {"fixed", "random"}
    assert report["heterogeneity"]["q"] == pytest.approx(_q(Y, V))
    assert report["prediction_interval"]["available"] is True
    assert len(report["studies"]) == len(Y)
    assert len(report["leave_one_out"]) == len(Y)
    assert len(report["influence"]) == len(Y)
    assert set(report["publication_bias"]) == {
        "egger",
        "begg",
        "trim_and_fill",
        "pet_peese",
        "fail_safe_n",
    }
    assert report.get("subgroups") is None
    assert report.get("meta_regression") is None
    assert report["summary"]["k"] == len(Y)
    assert report["summary"]["estimate"] == pytest.approx(report["pooled"]["random"]["estimate"])
    assert any("not clinical advice" in note for note in report["summary"]["notes"])
    # Deterministic and JSON-serializable.
    assert run_meta_analysis(records, moderators=[], measure="md") == report
    json.dumps(report)


def test_run_meta_analysis_insufficient_studies():
    report = run_meta_analysis([{"study": "only", "effect": 0.5, "se": 0.2}])
    assert report["status"] == "insufficient_studies"
    assert "random" not in report["pooled"]
    assert report["summary"]["k"] == 1
    assert any("two studies" in note for note in report["summary"]["notes"])


def test_run_meta_analysis_variance_column():
    records = [{"effect": float(y), "variance": float(v)} for y, v in zip(Y, V, strict=True)]
    report = run_meta_analysis(records)
    assert report["pooled"]["fixed"]["estimate"] == pytest.approx(_fe(Y, V)[0])


def test_run_meta_analysis_groups_and_moderators():
    groups = ["a", "a", "a", "b", "b", "b", "b"]
    ages = [30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0]
    records = [
        {
            "study": f"S{index + 1}",
            "effect": float(Y[index]),
            "se": float(np.sqrt(V[index])),
            "group": groups[index],
            "age": ages[index],
        }
        for index in range(len(Y))
    ]
    report = run_meta_analysis(records, group="group", moderators=["age"])
    assert report["subgroups"] is not None
    assert report["subgroups"]["df_between"] == 1
    assert report["meta_regression"] is not None
    assert report["meta_regression"]["moderators"] == ["age"]
    assert any("Subgroup" in note or "subgroup" in note for note in report["summary"]["notes"]) or (
        report["subgroups"]["pval"] >= 0.05
    )


def test_run_meta_analysis_skips_constant_moderators():
    records = _records(age=40.0)
    report = run_meta_analysis(records, moderators=["age"])
    assert report.get("meta_regression") is None


def test_run_meta_analysis_measure_interpretation():
    report = run_meta_analysis(_records(), measure="or")
    notes = report["summary"]["notes"]
    assert any("original scale" in note for note in notes)
    plain = run_meta_analysis(_records())
    assert not any("original scale" in note for note in plain["summary"]["notes"])


def test_run_meta_analysis_rejects_bad_level():
    with pytest.raises(ValueError, match="level"):
        run_meta_analysis(_records(), level=1.5)


# ── Report ────────────────────────────────────────────────────────────


def test_render_markdown_contains_sections():
    groups = ["a", "a", "a", "b", "b", "b", "b"]
    records = [
        {
            "study": f"S{index + 1}",
            "effect": float(Y[index]),
            "se": float(np.sqrt(V[index])),
            "group": groups[index],
            "age": float(index * 10 + 30),
        }
        for index in range(len(Y))
    ]
    report = run_meta_analysis(records, group="group", moderators=["age"], measure="smd")
    rendered = render_markdown(report)
    for heading in (
        "# Meta-analysis report",
        "## Pooled effects",
        "## Heterogeneity",
        "## Prediction interval",
        "## Studies",
        "## Leave-one-out",
        "## Influence diagnostics",
        "## Publication bias",
        "## Subgroups",
        "## Meta-regression",
        "## Notes",
    ):
        assert heading in rendered
    assert rendered.endswith("\n")


def test_render_markdown_minimal_report():
    report = run_meta_analysis([{"effect": 0.5, "se": 0.2}])
    rendered = render_markdown(report)
    assert "# Meta-analysis report" in rendered
    assert "insufficient_studies" in rendered


def test_write_markdown(tmp_path):
    report = run_meta_analysis(_records())
    destination = tmp_path / "nested" / "report.md"
    written = write_markdown(report, destination)
    assert written == destination
    assert destination.read_text(encoding="utf-8").startswith("# Meta-analysis report")


# ── IO and CLI ────────────────────────────────────────────────────────


def test_load_meta_data_csv_tsv_json(tmp_path):
    csv_path = tmp_path / "studies.csv"
    csv_path.write_text("study,effect,se\nA,0.5,0.2\nB,0.1,0.3\n", encoding="utf-8")
    assert load_meta_data(csv_path) == [
        {"study": "A", "effect": "0.5", "se": "0.2"},
        {"study": "B", "effect": "0.1", "se": "0.3"},
    ]

    tsv_path = tmp_path / "studies.tsv"
    tsv_path.write_text("study\teffect\tse\nA\t0.5\t0.2\n", encoding="utf-8")
    assert load_meta_data(tsv_path) == [{"study": "A", "effect": "0.5", "se": "0.2"}]

    json_path = tmp_path / "studies.json"
    json_path.write_text(
        json.dumps({"studies": [{"study": "A", "effect": 0.5, "se": 0.2}]}), encoding="utf-8"
    )
    assert load_meta_data(json_path) == [{"study": "A", "effect": 0.5, "se": 0.2}]

    list_path = tmp_path / "list.json"
    list_path.write_text(json.dumps([{"effect": 1, "se": 0.5}]), encoding="utf-8")
    assert load_meta_data(list_path) == [{"effect": 1, "se": 0.5}]


def test_load_meta_data_rejects_unsupported(tmp_path):
    path = tmp_path / "studies.xlsx"
    path.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        load_meta_data(path)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"nope": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        load_meta_data(bad)


def test_write_json_round_trip(tmp_path):
    report = run_meta_analysis(_records())
    destination = tmp_path / "nested" / "report.json"
    written = write_json(report, destination)
    assert written == destination
    assert json.loads(destination.read_text(encoding="utf-8"))["dataset"]["k"] == len(Y)


def test_cli_writes_json(tmp_path):
    source = tmp_path / "studies.csv"
    source.write_text(
        "study,effect,se\n"
        + "\n".join(f"S{i},{y},{math.sqrt(v)}" for i, (y, v) in enumerate(zip(Y, V, strict=True))),
        encoding="utf-8",
    )
    output = tmp_path / "out" / "report.json"
    assert meta_main(["--input", str(source), "--output", str(output), "--no-bias"]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["status"] == "ready"
    assert "publication_bias" not in payload


def test_cli_markdown_stdout(tmp_path, capsys):
    source = tmp_path / "studies.json"
    source.write_text(json.dumps(_records()), encoding="utf-8")
    assert meta_main(["--input", str(source), "--format", "markdown"]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("# Meta-analysis report")


def test_cli_returns_nonzero_for_single_study(tmp_path):
    source = tmp_path / "one.csv"
    source.write_text("effect,se\n0.5,0.2\n", encoding="utf-8")
    assert meta_main(["--input", str(source)]) == 1
