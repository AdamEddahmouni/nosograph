"""Unit tests for the GWAS Catalog association fetcher (no network)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from med_research.biomed.imports.gwas_catalog_adapter import GwasCatalogImportAdapter
from med_research.biomed.models import ResourcePolicy
from scripts.fetch_gwas_catalog_associations import (
    curie_from_uri,
    filter_association_stream,
    registry_trait_ids,
    trait_curies,
)

pytestmark = pytest.mark.unit

HEADER = "STUDY ACCESSION\tMAPPED_TRAIT_URI\tMAPPED_GENE\tSNP_ID_CURRENT\tP-VALUE\n"
ROWS = (
    "GCST1\thttp://purl.obolibrary.org/obo/MONDO_0007915\tSTAT4\t1\t1e-9\n"
    "GCST2\thttp://www.ebi.ac.uk/efo/EFO_0000685\tPTPN22\t2\t1e-8\n"
    "GCST3\thttp://purl.obolibrary.org/obo/GO_0000001\tX\t3\t1e-7\n"
)


def test_curie_from_uri_handles_urls_and_bare_ids():
    assert curie_from_uri("http://purl.obolibrary.org/obo/MONDO_0007915") == "MONDO:0007915"
    assert curie_from_uri("http://www.ebi.ac.uk/efo/EFO_0000685") == "EFO:0000685"
    assert curie_from_uri("EFO_0000685") == "EFO:0000685"
    assert curie_from_uri("") == ""


def test_trait_curies_splits_multiple_uris():
    field = "http://purl.obolibrary.org/obo/MONDO_0007915, http://www.ebi.ac.uk/efo/EFO_0000685"
    assert trait_curies(field) == ["MONDO:0007915", "EFO:0000685"]


def test_registry_trait_ids_reads_efo_and_mondo(tmp_path: Path):
    path = tmp_path / "registry.json"
    path.write_text(
        json.dumps(
            {"diseases": [{"id": "sle", "efo_id": "EFO_0001234", "mondo_id": "MONDO:0007915"}]}
        ),
        encoding="utf-8",
    )
    assert registry_trait_ids(path) == {"EFO:0001234", "MONDO:0007915"}


def test_filter_association_stream_keeps_registry_traits():
    header, rows, stats = filter_association_stream(
        io.StringIO(HEADER + ROWS), {"MONDO:0007915", "EFO:0000685"}
    )
    assert header[0] == "STUDY ACCESSION"
    assert [row[0] for row in rows] == ["GCST1", "GCST2"]
    assert stats == {"scanned": 3, "kept": 2}


def test_filter_association_stream_respects_limit():
    _, rows, _ = filter_association_stream(
        io.StringIO(HEADER + ROWS), {"MONDO:0007915", "EFO:0000685"}, limit=1
    )
    assert len(rows) == 1


def test_filter_rejects_missing_trait_column():
    with pytest.raises(ValueError, match="MAPPED_TRAIT_URI"):
        filter_association_stream(io.StringIO("A\tB\n1\t2\n"), {"MONDO:1"})


def test_adapter_parses_the_filtered_rows(tmp_path: Path):
    header, rows, _ = filter_association_stream(io.StringIO(HEADER + ROWS), {"MONDO:0007915"})
    path = tmp_path / "filtered.tsv"
    path.write_text(
        "\t".join(header) + "\n" + "".join("\t".join(row) + "\n" for row in rows),
        encoding="utf-8",
    )
    policy = ResourcePolicy(resource_name="gwas_catalog", redistribution_policy="user_supplied")
    bundle = GwasCatalogImportAdapter().parse(path, policy, version="test")
    assert bundle.counts.claims == 1
    assert bundle.counts.evidence == 1
