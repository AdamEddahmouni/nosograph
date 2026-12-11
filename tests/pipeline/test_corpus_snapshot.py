"""Unit tests for the PubMed corpus snapshot builder."""

from __future__ import annotations

import pytest

from med_research.pipeline.literature_mining.corpus_snapshot import (
    build_corpus_snapshot,
    corpus_fetcher,
)

pytestmark = pytest.mark.unit


def _fake_search(query: str, limit: int) -> list[dict]:
    assert limit == 25
    return [
        {
            "id": "111",
            "title": "STAT4 and IRF5 in systemic lupus erythematosus",
            "snippet": "STAT4 risk alleles were associated with interferon activity.",
            "year": "2015",
            "source": "Nat Genet",
        },
        {
            "id": "111",  # duplicate PMID across queries must be dropped
            "title": "STAT4 duplicate",
            "snippet": "",
            "year": "2015",
            "source": "Nat Genet",
        },
        {
            "id": "222",
            "title": "Unrelated cardiology study",
            "snippet": "No tracked gene appears here.",
            "year": "2020",
            "source": "Circulation",
        },
    ]


def test_snapshot_shape_and_dedupe():
    snapshot = build_corpus_snapshot("sle", max_per_query=25, search=_fake_search)
    entry = snapshot["diseases"]["sle"]
    assert entry["mondo_id"] == "MONDO:0007915"
    assert entry["disease_name"]
    assert snapshot["release"]
    pmids = [article["pmid"] for article in entry["articles"]]
    assert pmids == ["111", "222"], "duplicate PMIDs must be collapsed"
    assert "STAT4" in entry["articles"][0]["genes"]
    assert entry["articles"][1]["genes"] == []


def test_gene_matching_respects_word_boundaries():
    def search(query: str, limit: int) -> list[dict]:
        return [
            {"id": "333", "title": "STAT4L2 pseudogene", "snippet": "pseudogene context only"},
            {"id": "444", "title": "A real STAT4 study", "snippet": ""},
        ]

    snapshot = build_corpus_snapshot("sle", search=search)
    articles = {article["pmid"]: article for article in snapshot["diseases"]["sle"]["articles"]}
    assert "STAT4" not in articles["333"]["genes"]
    assert articles["444"]["genes"] == ["STAT4"]


def test_unknown_disease_raises():
    with pytest.raises(ValueError):
        build_corpus_snapshot("definitely_not_a_disease", search=_fake_search)


def test_pubmed_tags_translate_to_europe_pmc_fields():
    from med_research.pipeline.literature_mining.corpus_snapshot import (
        _translate_for_europe_pmc,
    )

    translated = _translate_for_europe_pmc(
        "(systemic lupus erythematosus[Title/Abstract]) AND "
        "(genetics[Title/Abstract] OR genomics[Title/Abstract])"
    )
    assert translated == (
        '(TITLE_ABS:"systemic lupus erythematosus") AND '
        '(TITLE_ABS:"genetics" OR TITLE_ABS:"genomics")'
    )
    assert _translate_for_europe_pmc("lupus[MeSH Terms]") == "lupus"


def test_corpus_fetcher_is_zero_argument():
    fetch = corpus_fetcher("sle", max_per_query=25, search=_fake_search)
    snapshot = fetch()
    assert "sle" in snapshot["diseases"]
