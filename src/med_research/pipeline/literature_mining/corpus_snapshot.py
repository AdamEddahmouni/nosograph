"""Build a persistent PubMed corpus snapshot for the sync lifecycle.

The retrieval half of the PubMed hybrid sync (#76): query each of a disease's
configured ``PUBMED_QUERIES``, deduplicate by PMID, and map the module's gene
symbols onto the returned title/abstract text. The result is the JSON payload
consumed by
:class:`~med_research.biomed.imports.pubmed_corpus_adapter.PubMedCorpusAdapter`
and pinned by :class:`~med_research.biomed.sync.sources.pubmed.PubMedSyncSource`.

Retrieval defaults to Europe PMC (the same client the evidence workspace uses),
so no NCBI key is required; pass ``search=`` to use Entrez instead. Gene
matching is deliberately simple word-boundary co-occurrence -- it is a
literature index, not a claim extractor.
"""

from __future__ import annotations

import re
from typing import Any, Callable

__all__ = ["build_corpus_snapshot", "corpus_fetcher"]

SearchFn = Callable[[str, int], list[dict[str, Any]]]


_FIELD_TAGS = {
    "title/abstract": "TITLE_ABS",
    "title": "TITLE",
    "abstract": "ABSTRACT",
}
_BOOLEAN = r"(?!\b(?:AND|OR|NOT)\b)"
_TOKEN = rf"(?<![\w.-]){_BOOLEAN}[\w.-]+"
_PHRASE_TAG_RE = re.compile(rf"({_TOKEN}(?:\s+{_TOKEN})*)\s*\[([^\]]+)\]")


def _translate_for_europe_pmc(query: str) -> str:
    """Translate PubMed bracket tags into Europe PMC field prefixes.

    Europe PMC searches full text by default, which is far broader than
    PubMed's title/abstract search, so ``systemic lupus erythematosus
    [Title/Abstract]`` must become ``TITLE_ABS:"systemic lupus erythematosus"``.
    Unknown tags are stripped; boolean operators are never absorbed into a
    phrase.
    """

    def replace(match: re.Match) -> str:
        phrase, tag = match.group(1).strip(), match.group(2).strip().lower()
        field = _FIELD_TAGS.get(tag)
        if not field:
            return phrase
        return f'{field}:"{phrase}"'

    translated = _PHRASE_TAG_RE.sub(replace, query)
    return re.sub(r"\s+", " ", translated).strip()


def _europe_pmc_search(query: str, limit: int) -> list[dict[str, Any]]:
    from med_research.pipeline.evidence.gatherer import search_europe_pmc

    return search_europe_pmc(_translate_for_europe_pmc(query), "pubmed", limit)


def _module_gene_symbols(disease_id: str) -> set[str]:
    from med_research.diseases.base import Disease

    payload = Disease(disease_id).load_genes()
    records = payload.get("genes", []) if isinstance(payload, dict) else payload
    symbols = {
        str(item.get("id") or item.get("symbol") or "").strip().upper()
        for item in records or []
        if isinstance(item, dict)
    }
    return {symbol for symbol in symbols if symbol}


def _mentioned_genes(text: str, genes: set[str]) -> list[str]:
    """Word-boundary co-occurrence matches, sorted for determinism."""
    if not text or not genes:
        return []
    found = [
        gene
        for gene in genes
        if re.search(rf"(?<![A-Za-z0-9-]){re.escape(gene)}(?![A-Za-z0-9-])", text, re.IGNORECASE)
    ]
    return sorted(found)


def build_corpus_snapshot(
    disease_id: str,
    *,
    max_per_query: int = 50,
    search: SearchFn | None = None,
) -> dict[str, Any]:
    """Retrieve the disease's PubMed queries and return a corpus payload.

    The payload matches the shape the sync's corpus adapter expects::

        {"release": "...", "diseases": {<slug>: {"mondo_id", "disease_name", "articles": [...]}}}

    Raises :class:`ValueError` when the disease is unknown or has no queries.
    """
    from med_research.diseases.base import Disease
    from med_research.diseases.identifiers import disease_mondo_id
    from med_research.timeutil import iso_utc

    disease = Disease(disease_id)
    queries = [str(query) for query in (disease.config.get("PUBMED_QUERIES") or []) if query]
    if not queries:
        raise ValueError(f"no PUBMED_QUERIES configured for {disease_id!r}")
    retrieve = search or _europe_pmc_search
    genes = _module_gene_symbols(disease_id)

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query in queries:
        for item in retrieve(query, max_per_query):
            pmid = str(item.get("id") or "").strip()
            if not pmid or pmid in seen:
                continue
            seen.add(pmid)
            items.append(item)

    articles: list[dict[str, Any]] = []
    for item in items:
        pmid = str(item.get("id") or "").strip()
        title = str(item.get("title") or "")
        snippet = str(item.get("snippet") or "")
        articles.append(
            {
                "pmid": pmid,
                "title": title,
                "journal": str(item.get("source") or ""),
                "year": str(item.get("year") or ""),
                "genes": _mentioned_genes(f"{title} {snippet}", genes),
            }
        )

    return {
        "release": iso_utc(),
        "diseases": {
            disease_id: {
                "mondo_id": disease_mondo_id(disease_id),
                "disease_name": disease.profile.name,
                "articles": articles,
            }
        },
    }


def corpus_fetcher(
    disease_id: str,
    *,
    max_per_query: int = 50,
    search: SearchFn | None = None,
) -> Callable[[], dict[str, Any]]:
    """A zero-argument fetcher for ``PubMedSyncSource(fetcher=...)`` (hybrid mode)."""

    def fetch() -> dict[str, Any]:
        return build_corpus_snapshot(disease_id, max_per_query=max_per_query, search=search)

    return fetch
