"""Offline tests for the ClinVar variant_summary converter and adapter bundle."""

from __future__ import annotations

import io
import json
from pathlib import Path

from med_research.biomed.imports.clinvar_adapter import ClinVarImportAdapter
from med_research.biomed.imports.service import ImportService
from med_research.biomed.models import ResourcePolicy
from scripts.fetch_clinvar_records import convert_rows, iter_variant_rows

HEADER = (
    "AlleleID",
    "GeneID",
    "GeneSymbol",
    "ClinicalSignificance",
    "PhenotypeIDS",
    "PhenotypeList",
    "VariationID",
)


def _tsv(*rows: tuple[str, ...]) -> str:
    lines = ["\t".join(HEADER)]
    lines.extend("\t".join(row) for row in rows)
    return "\n".join(lines) + "\n"


def _records(*rows: tuple[str, ...], limit: int = 10) -> list[dict[str, str]]:
    parsed = iter_variant_rows(io.StringIO(_tsv(*rows)))
    return convert_rows(parsed, limit=limit)


def _policy() -> ResourcePolicy:
    return ResourcePolicy(
        resource_name="clinvar",
        license_id="Public Domain",
        license_url="https://www.ncbi.nlm.nih.gov/clinvar/",
        redistribution_policy="user_supplied",
    )


def test_convert_rows_filters_dedupes_and_caps() -> None:
    rows = (
        # Kept; the duplicate below is dropped.
        ("1", "6775", "STAT4", "Pathogenic", "MedGen:C001;MONDO:0007915", "Lupus", "123"),
        ("2", "6775", "STAT4", "Likely pathogenic", "MONDO:0007915", "Lupus", "124"),
        # Wrong significance.
        ("3", "26191", "PTPN22", "Benign", "MONDO:0007915", "Lupus", "125"),
        # No MONDO id.
        ("4", "7128", "TNFAIP3", "Pathogenic", "OMIM:123456", "Autoimmune disease", "126"),
        # Kept with a different condition.
        (
            "5",
            "7128",
            "TNFAIP3",
            "Pathogenic/Likely pathogenic",
            "Orphanet:1,MONDO:0001855",
            "Autoimmune disease",
            "127",
        ),
        # Missing gene symbol.
        ("6", "9999", "-", "Pathogenic", "MONDO:0007915", "Lupus", "128"),
        # Missing VariationID falls back to the AlleleID-based adapter record id.
        ("7", "11277", "TREX1", "Likely pathogenic", "MONDO:0000160", "Aicardi syndrome", "-"),
        # Several phenotype names cannot be mapped to one MONDO id reliably.
        ("8", "7157", "TP53", "Pathogenic", "MONDO:0007254", "Breast cancer|Li-Fraumeni", "129"),
    )

    records = _records(*rows)

    assert [(item["gene_symbol"], item["condition_curie"]) for item in records] == [
        ("STAT4", "MONDO:0007915"),
        ("TNFAIP3", "MONDO:0001855"),
        ("TREX1", "MONDO:0000160"),
        ("TP53", "MONDO:0007254"),
    ]
    assert records[0] == {
        "vcv_id": "VCV000000123",
        "gene_symbol": "STAT4",
        "gene_id": "6775",
        "condition_curie": "MONDO:0007915",
        "condition_name": "Lupus",
        "clinical_significance": "Pathogenic",
    }
    assert records[2]["vcv_id"] == "ClinVar:Allele7"
    assert records[3]["condition_name"] == "MONDO:0007254"

    assert len(_records(*rows, limit=2)) == 2


def test_converted_json_parses_and_imports_into_temporary_store(tmp_path, repository) -> None:
    rows = (
        ("1", "6775", "STAT4", "Pathogenic", "MONDO:0007915", "Lupus", "123"),
        ("2", "7128", "TNFAIP3", "Likely pathogenic", "MONDO:0001855", "Autoimmune", "124"),
    )
    artifact = tmp_path / "clinvar_records.json"
    artifact.write_text(json.dumps(_records(*rows)), encoding="utf-8")

    bundle = ClinVarImportAdapter().parse(Path(artifact), policy=_policy())

    assert bundle.snapshot.resource_name == "clinvar"
    assert bundle.counts.entities == 4
    assert bundle.counts.claims == 2
    assert bundle.counts.evidence == 2

    report = ImportService(repository).import_bundle(bundle)
    assert report.snapshot_id == bundle.snapshot.id
    assert report.counts.claims == 2
    assert repository.get_active_snapshot("clinvar") is not None
