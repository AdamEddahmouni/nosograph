"""Unit tests for GWAS x expression convergence helpers."""

from __future__ import annotations

import pytest

from med_research.biomed.gwas_expression_convergence import (
    evaluate_convergence,
    expression_genes,
    load_expression_consensus,
    permutation_p_value,
    rank_convergent_targets,
)

pytestmark = pytest.mark.unit


def test_load_expression_consensus_flattens_directions() -> None:
    consensus = load_expression_consensus(["sle"])
    genes = consensus["sle"]
    assert genes
    entry = next(iter(genes.values()))
    assert entry["direction"] in {"upregulated", "downregulated"}
    assert "confidence" in entry


def test_load_expression_consensus_unknown_disease_is_empty() -> None:
    assert load_expression_consensus(["not_a_disease"]) == {"not_a_disease": {}}


def test_expression_genes_uppercases() -> None:
    assert expression_genes({"irf5": {}, "STAT1": {}}) == {"IRF5", "STAT1"}


def test_rank_convergent_targets_only_intersection_and_sorted() -> None:
    gwas = {"IRF5": 1e-9, "STAT1": 1e-20, "NOT_EXPRESSED": 1e-30}
    expression = {
        "IRF5": {"direction": "upregulated", "confidence": 0.9, "fold_change": 2.0},
        "STAT1": {"direction": "upregulated", "confidence": 0.9, "fold_change": 3.0},
        "ONLY_EXPRESSED": {"direction": "downregulated", "confidence": 1.0},
    }
    targets = rank_convergent_targets(gwas, expression)
    assert [t["gene"] for t in targets] == ["STAT1", "IRF5"]
    assert targets[0]["score"] > targets[1]["score"]
    assert rank_convergent_targets(gwas, expression, top_n=1)[0]["gene"] == "STAT1"


def test_rank_convergent_targets_handles_bad_p_value() -> None:
    targets = rank_convergent_targets(
        {"IRF5": "not-a-number"}, {"IRF5": {"direction": "up", "confidence": 0.5}}
    )
    assert targets[0]["gwas_best_p"] == 1.0


def test_permutation_p_value_edge_cases() -> None:
    universe = [f"G{i}" for i in range(100)]
    assert permutation_p_value(set(), {"A"}, universe, permutations=10, seed=0) == 1.0
    assert permutation_p_value({"A"}, set(), universe, permutations=10, seed=0) == 1.0
    with pytest.raises(ValueError):
        permutation_p_value({"A"}, {"A"}, universe, permutations=0, seed=0)


def test_permutation_p_value_planted_overlap_is_small() -> None:
    universe = [f"G{i}" for i in range(200)]
    gwas = set(universe[:40])
    expression = set(universe[:40])
    p_value = permutation_p_value(gwas, expression, universe, permutations=200, seed=0)
    assert p_value <= 0.05


def test_permutation_p_value_disjoint_sets_is_one() -> None:
    universe = [f"G{i}" for i in range(50)]
    assert permutation_p_value({"X"}, {"Y"}, universe, permutations=50, seed=0) == 1.0


def test_evaluate_convergence_aggregates_and_skips_missing() -> None:
    gwas = {
        "d1": {"STAT1": 1e-12, "IRF5": 1e-9, "MX1": 1e-5},
        "d2": {"PTPN22": 1e-8},
        "d3": {},
    }
    expression = {
        "d1": {
            "STAT1": {"direction": "upregulated", "confidence": 0.9},
            "IRF5": {"direction": "upregulated", "confidence": 0.8},
            "IFIT1": {"direction": "upregulated", "confidence": 0.7},
        },
        "d2": {"PTPN22": {"direction": "downregulated", "confidence": 0.6}},
        "d3": {"SOMETHING": {"direction": "upregulated", "confidence": 0.5}},
    }
    result = evaluate_convergence(gwas, expression, permutations=100, seed=0)
    by_id = {row["disease_id"]: row for row in result["per_disease"]}
    assert set(by_id) == {"d1", "d2"}
    assert by_id["d1"]["overlap"] == 2
    assert by_id["d2"]["overlap"] == 1
    aggregate = result["aggregate"]
    assert aggregate["evaluated_diseases"] == 2
    assert aggregate["total_overlap"] == 3
    assert aggregate["mean_overlap_ratio"] > 0
    assert 0.0 <= aggregate["fraction_significant"] <= 1.0


def test_evaluate_convergence_is_deterministic() -> None:
    gwas = {"d1": {"A": 1e-5, "B": 1e-3}}
    expression = {"d1": {"A": {"direction": "up", "confidence": 0.9}}}
    first = evaluate_convergence(gwas, expression, permutations=50, seed=7)
    second = evaluate_convergence(gwas, expression, permutations=50, seed=7)
    assert first == second
