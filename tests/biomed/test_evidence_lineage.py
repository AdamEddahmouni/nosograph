"""Unit tests for study-lineage evidence deduplication (NV-1)."""

from __future__ import annotations

import pytest

from med_research.biomed.evidence_lineage import (
    build_lineage_components,
    lineage_metrics,
    normalize_identifier,
    record_identifiers,
    simulate_lineage_corpus,
)

pytestmark = pytest.mark.unit


def _record(record_id: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "source_record_id": record_id,
        "citation_ids": [],
        "source_url": None,
        "attributes": {},
    }
    payload.update(overrides)
    return payload


def test_normalize_identifier_collapses_doi_forms():
    assert normalize_identifier("https://doi.org/10.1000/ABC") == "doi:10.1000/abc"
    assert normalize_identifier("doi: 10.1000/abc") == "doi:10.1000/abc"
    assert normalize_identifier("10.1000/ABC", kind="doi") == "doi:10.1000/abc"


def test_normalize_identifier_namespaces_pmid_trial_and_variant():
    assert normalize_identifier("PMID: 12345") == "pmid:12345"
    assert normalize_identifier("12345", kind="pmid") == "pmid:12345"
    assert normalize_identifier("nct00001234") == "nct:NCT00001234"
    assert normalize_identifier("VCV000012345") == "vcv:VCV000012345"
    assert normalize_identifier("  ") == ""


def test_record_identifiers_collects_every_channel():
    record = _record(
        "r1",
        citation_ids=["PMID:123"],
        source_url="https://example.org/x",
        attributes={"doi": "10.1/x", "nct_id": "NCT0001", "unrelated": "z"},
    )
    identifiers = record_identifiers(record)
    assert "r1" in identifiers
    assert "pmid:123" in identifiers
    assert "doi:10.1/x" in identifiers
    assert "nct:NCT0001" in identifiers
    assert "https://example.org/x" in identifiers
    assert "z" not in identifiers


def test_components_collapse_transitive_cross_channel_links():
    records = [
        _record("r1", attributes={"pmid": "42"}),
        _record("r2", attributes={"pmid": "42", "doi": "10.1/x"}),
        _record("r3", attributes={"doi": "10.1/x"}),
        _record("r4", attributes={"pmid": "99"}),
    ]
    components = build_lineage_components(records)
    assert [set(component) for component in components] == [{0, 1, 2}, {3}]


def test_metric_collapses_duplicates_without_merging_distinct():
    corpus = simulate_lineage_corpus(studies=20, copies=2, distinct_pair_count=30, seed=3)
    metrics = lineage_metrics(
        corpus.records,
        duplicate_pairs=corpus.duplicate_pairs,
        distinct_pairs=corpus.distinct_pairs,
    )
    assert metrics.duplicate_collapse_rate == 1.0
    assert metrics.false_merge_rate == 0.0
    assert metrics.raw_source_count == 40
    assert metrics.lineage_source_count == 20
    assert metrics.lineage_reduction_fraction == 0.5


def test_corpus_is_deterministic():
    first = simulate_lineage_corpus(seed=7)
    second = simulate_lineage_corpus(seed=7)
    assert first.records == second.records
    assert first.duplicate_pairs == second.duplicate_pairs
    assert first.distinct_pairs == second.distinct_pairs


def test_record_without_identifiers_is_its_own_component():
    components = build_lineage_components([{}, {}])
    assert len(components) == 2


def test_metrics_without_pairs_are_zero():
    metrics = lineage_metrics([_record("a"), _record("b")])
    assert metrics.duplicate_collapse_rate == 0.0
    assert metrics.false_merge_rate == 0.0
    assert metrics.lineage_reduction_fraction == 0.0
