"""Unit tests for HPO phenotype similarity and differential-diagnosis helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.biomed.phenotype_similarity import (
    ancestor_closure,
    apply_closure,
    build_index,
    evaluate_leave_one_out,
    idf_weights,
    merge_hpoa_by_mondo,
    parse_hpoa,
    parse_obo,
    parse_obo_xrefs,
    rank_candidates,
    split_profile,
    weighted_jaccard,
)

pytestmark = pytest.mark.unit

HP_OBO = """format-version: 1.2

[Term]
id: HP:0000001
name: All

[Term]
id: HP:0000002
name: Abnormality of body height
is_a: HP:0000001 ! All

[Term]
id: HP:0000003
name: Short stature
is_a: HP:0000002 ! Abnormality of body height
"""

MONDO_OBO = """format-version: 1.2

[Term]
id: MONDO:0000001
name: Active disease
xref: OMIM:100000

[Term]
id: MONDO:0000002
name: Obsolete disease
is_obsolete: true
xref: OMIM:200000
"""

HPOA = """#description: fixture
#version: 2026-01-01
database_id\tdisease_name\tqualifier\thpo_id\thpo_name\tfrequency\tsonset\tmodifier\taspect\tcuration_status\txref
OMIM:100000\tActive disease\t\tHP:0000003\tShort stature\t-\t\t\tP\t\t
OMIM:100000\tActive disease\tNOT\tHP:0000002\tTall\t-\t\t\tP\t\t
OMIM:200000\tObsolete disease\t\tHP:0000003\tShort stature\t-\t\t\tP\t\t
"""


@pytest.fixture
def hp_obo(tmp_path: Path) -> Path:
    path = tmp_path / "hp.obo"
    path.write_text(HP_OBO, encoding="utf-8")
    return path


@pytest.fixture
def mondo_obo(tmp_path: Path) -> Path:
    path = tmp_path / "mondo.obo"
    path.write_text(MONDO_OBO, encoding="utf-8")
    return path


@pytest.fixture
def hpoa(tmp_path: Path) -> Path:
    path = tmp_path / "phenotype.hpoa"
    path.write_text(HPOA, encoding="utf-8")
    return path


def test_parse_obo_and_ancestor_closure(hp_obo: Path) -> None:
    ontology = parse_obo(hp_obo)
    assert ontology["HP:0000003"]["name"] == ["Short stature"]
    closure = ancestor_closure(ontology)
    assert closure["HP:0000003"] == {"HP:0000003", "HP:0000002", "HP:0000001"}


def test_apply_closure_expands_terms(hp_obo: Path) -> None:
    closure = ancestor_closure(parse_obo(hp_obo))
    expanded = apply_closure({"a": {"HP:0000003"}}, closure)
    assert expanded["a"] == {"HP:0000003", "HP:0000002", "HP:0000001"}


def test_parse_obo_xrefs_skips_obsolete(mondo_obo: Path) -> None:
    xrefs = parse_obo_xrefs(mondo_obo, prefix_filter=("OMIM",))
    assert xrefs == {"OMIM:100000": "MONDO:0000001"}


def test_parse_hpoa_excludes_not_rows(hpoa: Path) -> None:
    profiles = parse_hpoa(hpoa)
    assert profiles["OMIM:100000"]["terms"] == {"HP:0000003"}
    assert profiles["OMIM:100000"]["name"] == "Active disease"


def test_merge_hpoa_by_mondo(hpoa: Path, mondo_obo: Path) -> None:
    merged = merge_hpoa_by_mondo(parse_hpoa(hpoa), parse_obo_xrefs(mondo_obo))
    assert merged == {"MONDO:0000001": {"HP:0000003"}}


def test_idf_weights_penalize_common_terms() -> None:
    weights = idf_weights({"a": {"COMMON", "RARE"}, "b": {"COMMON"}, "c": {"COMMON"}})
    assert weights["COMMON"] < weights["RARE"]


def test_weighted_jaccard_bounds() -> None:
    weights = {"a": 1.0, "b": 1.0}
    assert weighted_jaccard({"a"}, {"a"}, weights) == 1.0
    assert weighted_jaccard({"a"}, {"b"}, weights) == 0.0
    assert weighted_jaccard(set(), {"a"}, weights) == 0.0


def test_rank_candidates_orders_by_similarity() -> None:
    candidates = {"close": {"X", "Y", "Z"}, "far": {"Q", "R"}}
    weights = {term: 1.0 for term in {"X", "Y", "Z", "Q", "R"}}
    index = build_index(candidates)
    ranking = rank_candidates({"X", "Y"}, candidates, weights, index)
    assert ranking[0][0] == "close"


def test_rank_candidates_totals_match_full_computation() -> None:
    candidates = {"a": {"X", "Y"}, "b": {"Y", "Z"}}
    weights = {"X": 1.0, "Y": 2.0, "Z": 1.0}
    index = build_index(candidates)
    totals = {key: sum(weights[t] for t in terms) for key, terms in candidates.items()}
    assert rank_candidates({"X", "Y"}, candidates, weights, index, totals) == (
        rank_candidates({"X", "Y"}, candidates, weights, index)
    )


def test_split_profile_is_deterministic_and_disjoint() -> None:
    terms = {f"T{i}" for i in range(10)}
    case, rest = split_profile(terms, seed=3)
    assert case | rest == terms
    assert not case & rest
    assert split_profile(terms, seed=3) == (case, rest)


def test_evaluate_leave_one_out_recovers_planted_families() -> None:
    shared = {f"S{i}" for i in range(4)}
    families = ("A", "B", "C", "D", "E")
    profiles = {
        family: frozenset(shared | {f"{family}{i}" for i in range(8)}) for family in families
    }
    # Mimic an ontology: every term rolls up to its family ancestor and a root.
    closure: dict[str, frozenset[str]] = {"ROOT": frozenset({"ROOT"})}
    for family in families:
        closure[f"ANC_{family}"] = frozenset({f"ANC_{family}", "ROOT"})
        for i in range(8):
            term = f"{family}{i}"
            closure[term] = frozenset({term, f"ANC_{family}", "ROOT"})
    for i in range(4):
        closure[f"S{i}"] = frozenset({f"S{i}", "ROOT"})

    result = evaluate_leave_one_out(
        profiles, closure=closure, seed=0, min_terms=10, max_evaluated=50
    )
    assert result["evaluated"] == 5
    assert result["top1_accuracy"] >= 0.8
    assert result["random_top1"] == pytest.approx(0.2)
