"""Unit tests for the cross-disease mechanism map and hold-out evaluation."""

from __future__ import annotations

import pytest

from med_research.biomed.mechanism_map import (
    build_mechanism_map,
    curated_disease_ids,
    evaluate_holdout,
    evaluate_pathway_holdout,
    jaccard,
    load_pathway_sets,
    precision_at_k,
    rank_by_frequency,
    rank_transfer_candidates,
    rank_transfer_candidates_pathway,
)

pytestmark = pytest.mark.unit


def test_jaccard_basic_and_empty():
    assert jaccard({"a", "b"}, {"b", "c"}) == pytest.approx(1 / 3)
    assert jaccard(set(), set()) == 0.0
    assert jaccard({"a"}, {"a"}) == 1.0


def test_build_mechanism_map_shared_vs_specific():
    gene_sets = {
        "d1": {"A", "B", "C"},
        "d2": {"B", "C", "D"},
        "d3": {"E"},
    }
    result = build_mechanism_map(gene_sets)
    assert result["diseases"]["d1"]["shared_genes"] == ["B", "C"]
    assert result["diseases"]["d1"]["specific_genes"] == ["A"]
    assert result["diseases"]["d3"]["shared_gene_count"] == 0
    assert result["shared_genes"]["B"] == ["d1", "d2"]
    top = result["pairwise_similarity"][0]
    assert {top["left"], top["right"]} == {"d1", "d2"}


def test_rank_transfer_candidates_excludes_target_seeds():
    gene_sets = {
        "t": {"A", "B"},
        "d1": {"A", "X"},
        "d2": {"B", "Y"},
    }
    ranking = rank_transfer_candidates("t", gene_sets)
    genes = [gene for gene, _ in ranking]
    assert "A" not in genes and "B" not in genes
    assert set(genes) == {"X", "Y"}


def test_rank_transfer_candidates_weights_by_similarity():
    gene_sets = {
        "t": {"A", "B", "C"},
        "close": {"A", "B", "P"},
        "far": {"C", "Q"},
    }
    scores = dict(rank_transfer_candidates("t", gene_sets))
    assert scores["P"] > scores["Q"]


def test_precision_at_k():
    ranking = [("A", 3.0), ("B", 2.0), ("C", 1.0)]
    assert precision_at_k(ranking, {"A", "C"}, 2) == 0.5
    assert precision_at_k(ranking, {"A", "C"}, 3) == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        precision_at_k(ranking, {"A"}, 0)


def test_rank_by_frequency_is_unweighted():
    gene_sets = {
        "t": {"A"},
        "d1": {"X"},
        "d2": {"X"},
        "d3": {"Y"},
    }
    scores = dict(rank_by_frequency("t", gene_sets))
    assert scores == {"X": 2.0, "Y": 1.0}


def test_evaluate_holdout_planted_signal_is_enriched():
    gene_sets = {
        "t": {"A", "SHARED"},
        "d1": {"SHARED", "A1"},
        "d2": {"A", "B1", "B2", "B3", "B4", "B5", "B6"},
    }
    result = evaluate_holdout("t", gene_sets, {"A1"}, k=1, n_permutations=100, seed=0)
    assert result.precision_at_k == 1.0
    assert result.enrichment_factor > 1.0
    assert result.expected_precision < result.precision_at_k
    assert 0.0 < result.null_p_value <= 1.0


def test_evaluate_holdout_clamps_k_to_candidates():
    gene_sets = {"t": {"A"}, "d1": {"A", "X"}}
    result = evaluate_holdout("t", gene_sets, {"X"}, k=10, n_permutations=5, seed=1)
    assert result.k == 1


def test_evaluate_holdout_requires_candidates():
    with pytest.raises(ValueError, match="no candidate genes"):
        evaluate_holdout("t", {"t": {"A"}}, {"B"}, k=5, n_permutations=5)


def test_evaluate_holdout_is_deterministic_for_a_seed():
    gene_sets = {
        "t": {"A", "B"},
        "d1": {"A", "X", "Y"},
        "d2": {"B", "Z"},
    }
    first = evaluate_holdout("t", gene_sets, {"X", "Z"}, k=2, seed=7, n_permutations=20)
    second = evaluate_holdout("t", gene_sets, {"X", "Z"}, k=2, seed=7, n_permutations=20)
    assert first.to_dict() == second.to_dict()


def test_rank_transfer_candidates_pathway_excludes_seeds_and_weights_similarity():
    gene_sets = {"t": {"A"}, "d1": {"A", "X"}, "d2": {"Y"}}
    pathway_sets = {
        "t": {"p1": {"A"}},
        "d1": {"p1": {"A", "X"}},
        "d2": {"p2": {"Y"}},
    }
    scores = dict(rank_transfer_candidates_pathway("t", pathway_sets, gene_sets))
    assert "A" not in scores
    assert "X" in scores
    # d2 shares nothing with the target, so its pathway contributes no weight.
    assert "Y" not in scores


def test_rank_transfer_candidates_pathway_normalizes_by_pathway_size():
    gene_sets = {"t": {"A"}, "d1": {"A", "SMALL", "BIG"}}
    pathway_sets = {
        "t": {},
        "d1": {
            "small": {"A", "SMALL"},
            "big": {"BIG", "G1", "G2", "G3", "G4"},
        },
    }
    scores = dict(rank_transfer_candidates_pathway("t", pathway_sets, gene_sets))
    assert scores["SMALL"] > scores["BIG"]


def test_evaluate_pathway_holdout_planted_signal_is_enriched():
    gene_sets = {"t": {"A"}, "d1": {"A", "S1"}, "d2": {"A", "B1", "B2"}}
    pathway_sets = {
        "t": {},
        "d1": {"p1": {"A", "S1"}},
        "d2": {"p2": {"A", "B1", "B2"}},
    }
    result = evaluate_pathway_holdout(
        "t", pathway_sets, gene_sets, {"S1"}, k=1, n_permutations=100, seed=0
    )
    assert result.precision_at_k == 1.0
    assert result.enrichment_factor > 1.0
    assert 0.0 < result.null_p_value <= 1.0


def test_evaluate_pathway_holdout_is_deterministic_for_a_seed():
    gene_sets = {"t": {"A"}, "d1": {"A", "S1"}, "d2": {"A", "B1"}}
    pathway_sets = {"t": {}, "d1": {"p1": {"A", "S1"}}, "d2": {"p2": {"A", "B1"}}}
    first = evaluate_pathway_holdout(
        "t", pathway_sets, gene_sets, {"S1"}, k=1, seed=3, n_permutations=20
    )
    second = evaluate_pathway_holdout(
        "t", pathway_sets, gene_sets, {"S1"}, k=1, seed=3, n_permutations=20
    )
    assert first.to_dict() == second.to_dict()


def test_evaluate_pathway_holdout_requires_candidates():
    with pytest.raises(ValueError, match="no pathway candidate genes"):
        evaluate_pathway_holdout("t", {"t": {}}, {"t": {"A"}}, {"B"}, k=5, n_permutations=5)


def test_load_pathway_sets_covers_every_curated_disease():
    pathway_sets = load_pathway_sets(curated_disease_ids())
    assert pathway_sets
    for disease_id, pathways in pathway_sets.items():
        assert pathways, f"{disease_id} has no pathway membership"
        for genes in pathways.values():
            assert all(gene == gene.upper() for gene in genes)
