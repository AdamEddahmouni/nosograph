"""Tests for the Mendelian randomization pipeline package."""

from __future__ import annotations

import csv
import json
import math
from typing import Any

import numpy as np
import pytest

from med_research.pipeline.mendelian_randomization.__main__ import main as mr_main
from med_research.pipeline.mendelian_randomization.engine import (
    instrument_strength,
    ivw,
    leave_one_out,
    mr_egger,
    run_mendelian_randomization,
    wald_ratios,
    weighted_median,
)
from med_research.pipeline.mendelian_randomization.harmonize import (
    harmonize_snps,
    is_palindromic,
)
from med_research.pipeline.mendelian_randomization.io import load_summary_stats, write_json


def _record(
    snp: str,
    beta_exposure: float,
    se_exposure: float,
    beta_outcome: float,
    se_outcome: float,
    *,
    ea_exposure: str = "A",
    oa_exposure: str = "G",
    ea_outcome: str = "A",
    oa_outcome: str = "G",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "snp": snp,
        "beta_exposure": beta_exposure,
        "se_exposure": se_exposure,
        "beta_outcome": beta_outcome,
        "se_outcome": se_outcome,
        "ea_exposure": ea_exposure,
        "oa_exposure": oa_exposure,
        "ea_outcome": ea_outcome,
        "oa_outcome": oa_outcome,
        **extra,
    }


def _synthetic_records(n: int = 40, seed: int = 42) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    bx = rng.uniform(0.1, 0.5, n)
    sx = rng.uniform(0.01, 0.05, n)
    sy = rng.uniform(0.05, 0.1, n)
    by = 0.4 * bx + rng.normal(0.0, 0.02, n)
    return [
        _record(
            f"rs{index + 1}",
            float(bx[index]),
            float(sx[index]),
            float(by[index]),
            float(sy[index]),
        )
        for index in range(n)
    ]


# ── Harmonization ───────────────────────────────────────────────────────


def test_is_palindromic():
    assert is_palindromic("A", "T")
    assert is_palindromic("t", "a")
    assert is_palindromic("C", "G")
    assert not is_palindromic("A", "G")


def test_harmonize_aligns_effect_alleles():
    records = [
        _record("rs1", 0.2, 0.05, 0.3, 0.08),
        _record("rs2", 0.2, 0.05, 0.3, 0.08, ea_outcome="G", oa_outcome="A"),
        _record("rs3", 0.2, 0.05, 0.3, 0.08, ea_outcome="T", oa_outcome="C"),
    ]
    result = harmonize_snps(records, orient_exposure=False)
    assert result["n_input"] == 3
    assert result["n_harmonized"] == 3
    by_snp = {snp["snp"]: snp for snp in result["snps"]}
    assert by_snp["rs1"]["beta_outcome"] == pytest.approx(0.3)
    assert by_snp["rs2"]["beta_outcome"] == pytest.approx(-0.3)
    # Complementary strand only: the allele is the same, so no sign change.
    assert by_snp["rs3"]["beta_outcome"] == pytest.approx(0.3)
    assert result["n_effect_allele_flips"] == 1
    assert result["n_strand_flips"] == 1


def test_harmonize_palindromic_policy():
    records = [
        _record(
            "rs1",
            0.2,
            0.05,
            0.3,
            0.08,
            ea_exposure="A",
            oa_exposure="T",
            ea_outcome="A",
            oa_outcome="T",
            eaf_exposure=0.5,
            eaf_outcome=0.5,
        ),
        _record(
            "rs2",
            0.2,
            0.05,
            0.3,
            0.08,
            ea_exposure="A",
            oa_exposure="T",
            ea_outcome="A",
            oa_outcome="T",
            eaf_exposure=0.2,
            eaf_outcome=0.2,
        ),
        _record(
            "rs3",
            0.2,
            0.05,
            0.3,
            0.08,
            ea_exposure="A",
            oa_exposure="T",
            ea_outcome="A",
            oa_outcome="T",
            eaf_exposure=0.2,
            eaf_outcome=0.8,
        ),
        _record(
            "rs4",
            0.2,
            0.05,
            0.3,
            0.08,
            ea_exposure="A",
            oa_exposure="T",
            ea_outcome="A",
            oa_outcome="T",
        ),
    ]
    result = harmonize_snps(records, orient_exposure=False)
    assert result["n_harmonized"] == 2
    assert result["drop_counts"]["palindromic_ambiguous"] == 2
    assert result["n_palindromic_kept"] == 2
    by_snp = {snp["snp"]: snp for snp in result["snps"]}
    assert by_snp["rs2"]["beta_outcome"] == pytest.approx(0.3)
    assert by_snp["rs3"]["beta_outcome"] == pytest.approx(-0.3)

    dropped_all = harmonize_snps(records, palindromic="drop_all", orient_exposure=False)
    assert dropped_all["n_harmonized"] == 0
    assert dropped_all["drop_counts"]["palindromic"] == 4

    kept_all = harmonize_snps(records, palindromic="keep", orient_exposure=False)
    assert kept_all["n_harmonized"] == 4


def test_harmonize_drops_invalid_incompatible_and_duplicates():
    records = [
        _record("rs1", 0.2, 0.05, 0.3, 0.08, ea_outcome="C", oa_outcome="A"),
        _record("rs2", 0.2, 0.05, 0.3, 0.08),
        _record("rs2", 0.2, 0.05, 0.3, 0.08),
        _record("rs3", 0.2, 0.0, 0.3, 0.08),
        _record("rs4", 0.0, 0.05, 0.3, 0.08),
        _record("rs5", 0.1, 0.05, 0.2, 0.1),
    ]
    result = harmonize_snps(records)
    assert result["n_harmonized"] == 2
    assert result["n_duplicates"] == 1
    assert result["drop_counts"] == {
        "duplicate": 1,
        "incompatible_alleles": 1,
        "invalid_values": 1,
        "zero_exposure": 1,
    }
    assert [entry["snp"] for entry in result["dropped"]] == ["rs1", "rs2", "rs3", "rs4"]


def test_harmonize_orients_exposure_positive():
    record = _record("rs1", -0.2, 0.05, 0.3, 0.08)
    oriented = harmonize_snps([record])
    assert oriented["snps"][0]["beta_exposure"] == pytest.approx(0.2)
    assert oriented["snps"][0]["beta_outcome"] == pytest.approx(-0.3)
    assert oriented["n_oriented"] == 1

    raw = harmonize_snps([record], orient_exposure=False)
    assert raw["snps"][0]["beta_exposure"] == pytest.approx(-0.2)
    assert raw["snps"][0]["beta_outcome"] == pytest.approx(0.3)
    assert raw["n_oriented"] == 0


# ── Estimators ─────────────────────────────────────────────────────────


def test_wald_ratios_delta_method():
    ratio = wald_ratios([0.5], [0.2], [0.1], [0.08], snp_ids=["rs1"])[0]
    expected_b = 0.2 / 0.5
    expected_se = math.sqrt(0.08**2 / 0.5**2 + 0.2**2 * 0.1**2 / 0.5**4)
    assert ratio["snp"] == "rs1"
    assert ratio["b"] == pytest.approx(expected_b)
    assert ratio["se"] == pytest.approx(expected_se)
    z = expected_b / expected_se
    assert ratio["pval"] == pytest.approx(math.erfc(abs(z) / math.sqrt(2)))


def test_ivw_matches_manual_weighted_estimator():
    bx = np.array([1.0, 2.0])
    by = np.array([0.5, 0.8])
    sx = np.array([0.05, 0.1])
    sy = np.array([0.1, 0.2])
    w = 1.0 / (sy**2 / bx**2 + by**2 * sx**2 / bx**4)
    expected_b = np.sum(w * bx * by) / np.sum(w * bx**2)
    expected_se = np.sqrt(1.0 / np.sum(w * bx**2))
    expected_q = np.sum(w * (by - expected_b * bx) ** 2)

    result = ivw(bx, by, sx, sy, multiplicative=False)
    assert result["b"] == pytest.approx(expected_b)
    assert result["se"] == pytest.approx(expected_se)
    assert result["q"] == pytest.approx(expected_q)
    assert result["q_df"] == 1
    assert result["weights"] == "delta"
    assert result["multiplicative"] is False

    first = ivw(bx, by, sx, sy, weights="first_order", multiplicative=False)
    w_first = 1.0 / sy**2
    assert first["b"] == pytest.approx(np.sum(w_first * bx * by) / np.sum(w_first * bx**2))

    second = ivw(bx, by, sx, sy, weights="second_order", multiplicative=False)
    w_second = bx**2 / sy**2
    assert second["b"] == pytest.approx(np.sum(w_second * bx * by) / np.sum(w_second * bx**2))


def test_ivw_multiplicative_random_effects():
    bx = np.array([1.0, 1.0, 1.0])
    by = np.array([0.1, 0.5, 1.0])
    sx = np.array([0.1, 0.1, 0.1])
    sy = np.array([0.1, 0.1, 0.1])
    fixed = ivw(bx, by, sx, sy, multiplicative=False)
    random = ivw(bx, by, sx, sy, multiplicative=True)
    first_order = ivw(bx, by, sx, sy, weights="first_order", multiplicative=False)

    assert first_order["se"] == pytest.approx(math.sqrt(1.0 / 300.0))
    assert random["q"] > 2
    assert random["se"] == pytest.approx(fixed["se"] * math.sqrt(random["q"] / 2))
    assert random["q_pval"] < 1e-5
    assert random["i_squared"] == pytest.approx((random["q"] - 2) / random["q"])


def test_mr_egger_recovers_exact_linear_relationship():
    bx = np.array([0.5, 1.0, 1.5, 2.0, 2.5, 3.0])
    by = 0.1 + 0.3 * bx
    sx = np.full(bx.size, 0.05)
    sy = np.full(bx.size, 0.1)
    result = mr_egger(bx, by, sx, sy)
    assert result["b"] == pytest.approx(0.3)
    assert result["intercept"] == pytest.approx(0.1)
    assert result["nsnp"] == 6
    assert result["pval"] < 0.05

    # Orientation is invariant: flipping an instrument flips both effects.
    flipped = mr_egger(-bx, -by, sx, sy)
    assert flipped["b"] == pytest.approx(result["b"])
    assert flipped["intercept"] == pytest.approx(result["intercept"])


def test_weighted_median_is_robust_to_one_outlier():
    bx = np.full(20, 0.1)
    by = np.full(20, 0.05)
    by[-1] = 5.0
    sx = np.full(20, 0.01)
    sy = np.full(20, 0.02)
    result = weighted_median(bx, by, sx, sy, nboot=100, seed=7)
    assert result["b"] == pytest.approx(0.5)
    assert result["se"] > 0
    assert 0 < result["pval"] < 1

    repeated = weighted_median(bx, by, sx, sy, nboot=100, seed=7)
    assert repeated["se"] == pytest.approx(result["se"])
    no_bootstrap = weighted_median(bx, by, sx, sy, nboot=0)
    assert no_bootstrap["b"] == pytest.approx(0.5)
    assert "se" not in no_bootstrap


def test_estimators_report_insufficient_instruments():
    assert ivw([1.0], [0.5], [0.1], [0.1])["error"]
    assert mr_egger([1.0, 2.0], [0.5, 0.6], [0.1, 0.1], [0.1, 0.1])["error"]
    assert weighted_median([1.0, 2.0], [0.5, 0.6], [0.1, 0.1], [0.1, 0.1])["error"]


def test_instrument_strength():
    result = instrument_strength([0.1, 0.2], [0.05, 0.05])
    assert result["n_instruments"] == 2
    assert result["mean_f"] == pytest.approx(10.0)
    assert result["median_f"] == pytest.approx(10.0)
    assert result["min_f"] == pytest.approx(4.0)
    assert result["n_below_10"] == 1
    assert result["proportion_below_10"] == pytest.approx(0.5)
    assert result["weak_instrument_warning"] is False

    weak = instrument_strength([0.01], [0.1])
    assert weak["weak_instrument_warning"] is True


def test_leave_one_out_reestimates_without_each_snp():
    bx = np.full(5, 0.2)
    by = np.array([0.1, 0.1, 0.1, 0.1, 2.0])
    sx = np.full(5, 0.05)
    sy = np.full(5, 0.1)
    entries = leave_one_out(bx, by, sx, sy, snp_ids=["a", "b", "c", "d", "e"])
    assert len(entries) == 5
    assert [entry["snp"] for entry in entries] == ["a", "b", "c", "d", "e"]
    outlier_removed = next(entry for entry in entries if entry["snp"] == "e")
    assert outlier_removed["b"] == pytest.approx(0.5)
    assert outlier_removed["delta"] < 0
    assert all("influential" in entry for entry in entries)


# ── Orchestration, IO and CLI ───────────────────────────────────────────


def test_run_mendelian_randomization_end_to_end():
    records = _synthetic_records()
    result = run_mendelian_randomization(records, nboot=50, seed=3)

    assert result["status"] == "ready"
    assert result["harmonization"]["n_harmonized"] == 40
    assert set(result["methods"]) == {"ivw", "mr_egger", "weighted_median"}
    assert result["methods"]["ivw"]["b"] == pytest.approx(0.4, abs=0.1)
    assert result["instruments"]["n_instruments"] == 40
    assert len(result["leave_one_out"]) == 40
    assert result["summary"]["n_instruments"] == 40
    assert result["summary"]["causal_evidence"] is True
    assert result["summary"]["notes"]
    json.dumps(result)  # Must be JSON-serializable.

    repeated = run_mendelian_randomization(records, nboot=50, seed=3)
    assert repeated == result


def test_run_mendelian_randomization_insufficient_instruments():
    result = run_mendelian_randomization([_record("rs1", 0.1, 0.05, 0.2, 0.1)])
    assert result["status"] == "insufficient_instruments"
    assert result["methods"] == {}
    assert result["harmonization"]["n_harmonized"] == 1
    assert result["summary"]["notes"]


def test_load_summary_stats_csv_tsv_and_json(tmp_path):
    csv_path = tmp_path / "stats.csv"
    csv_path.write_text("snp,beta_exposure,se_exposure\nrs1,0.2,0.05\n", encoding="utf-8")
    assert load_summary_stats(csv_path) == [
        {"snp": "rs1", "beta_exposure": "0.2", "se_exposure": "0.05"}
    ]

    tsv_path = tmp_path / "stats.tsv"
    tsv_path.write_text("snp\tbeta_exposure\nrs1\t0.2\n", encoding="utf-8")
    assert load_summary_stats(tsv_path)[0]["snp"] == "rs1"

    json_path = tmp_path / "stats.json"
    json_path.write_text(
        json.dumps({"snps": [{"snp": "rs1", "beta_exposure": 0.2}]}),
        encoding="utf-8",
    )
    assert load_summary_stats(json_path) == [{"snp": "rs1", "beta_exposure": 0.2}]

    list_path = tmp_path / "list.json"
    list_path.write_text(json.dumps([{"snp": "rs2"}]), encoding="utf-8")
    assert load_summary_stats(list_path) == [{"snp": "rs2"}]

    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps({"foo": 1}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_summary_stats(bad_path)
    with pytest.raises(ValueError):
        load_summary_stats(tmp_path / "stats.xlsx")


def test_write_json_creates_parent_directories(tmp_path):
    path = write_json({"b": 1.0}, tmp_path / "nested" / "report.json")
    assert json.loads(path.read_text(encoding="utf-8")) == {"b": 1.0}


def test_cli_main_writes_report(tmp_path):
    records = _synthetic_records(n=10)
    input_path = tmp_path / "input.csv"
    with input_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    output_path = tmp_path / "report.json"

    code = mr_main(
        [
            "--input",
            str(input_path),
            "--output",
            str(output_path),
            "--nboot",
            "20",
            "--seed",
            "1",
        ]
    )
    assert code == 0
    report = json.loads(output_path.read_text(encoding="utf-8"))
    assert report["status"] == "ready"
    assert report["methods"]["ivw"]["b"] == pytest.approx(0.4, abs=0.2)
