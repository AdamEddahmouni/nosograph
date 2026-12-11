"""GWAS Catalog association import adapter.

Parses a GWAS Catalog association export (TSV download or the equivalent JSON
records) into gene-disease claims. One claim is emitted per unique
``(condition, gene)`` pair; every upstream association row becomes supporting
evidence carrying the study accession, SNP and reported p-value.

Column names are matched case-insensitively against the documented GWAS
Catalog headers (``MAPPED_TRAIT_URI``, ``MAPPED_GENE``,
``REPORTED GENE(S)``, ``STUDY ACCESSION``, ``SNP_ID_CURRENT``, ``P-VALUE``)
and against normalized snake_case JSON keys, so both artifacts work.

Disease CURIEs come from the mapped-trait URI (EFO/MONDO/HP). When the caller
supplies an exact ``mondo_mappings`` table (as the sync lifecycle does), a
matching trait CURIE is joined to its MONDO id; otherwise the original CURIE
is kept and an ``unmapped_trait_curie`` warning is recorded.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable, Mapping
from uuid import UUID

from med_research.biomed.identifiers import claim_evidence_uuid, claim_uuid, normalize_curie
from med_research.biomed.imports.models import ImportBundle, ImportWarning
from med_research.biomed.models import (
    Claim,
    ClaimEvidence,
    EvidenceDirection,
    Predicate,
    ResourcePolicy,
)

_DISEASE_KEYS = ("disease_curie", "condition_curie", "mapped_trait_uri", "trait_uri")
_GENE_KEYS = ("gene", "gene_symbol", "mapped_gene", "reported_genes")
_STUDY_KEYS = ("study_accession", "study", "accession")
_SNP_KEYS = ("snp", "snp_id_current", "snps", "variant")
_PVALUE_KEYS = ("p_value", "pvalue", "p-value")
_TRAIT_KEYS = ("mapped_trait", "disease_trait", "trait")

_NON_GENE_MARKERS = {"intergenic", "nr", "n/a", "na", "none", "-", ""}


class GwasCatalogImportAdapter:
    """Adapter for GWAS Catalog association exports."""

    resource_name = "gwas_catalog"
    supported_formats = ("tsv", "json")

    def parse(
        self,
        path: Path,
        policy: ResourcePolicy,
        *,
        mondo_mappings: Mapping[str, str] | None = None,
        version: str | None = None,
        **kwargs: object,
    ) -> ImportBundle:
        del kwargs
        path = Path(path)
        bundle = ImportBundle.from_artifact(
            policy=policy,
            artifact_path=path,
            upstream_version=(version or "").strip() or _upstream_version(path),
            artifact_format=path.suffix.lstrip(".").lower(),
            namespace_prefix="GWAS",
            name="GWAS Catalog Associations",
        )
        records = _read_records(path)
        return self._populate(bundle, records, dict(mondo_mappings or {}))

    def _populate(
        self,
        bundle: ImportBundle,
        records: Iterable[dict[str, Any]],
        mondo_mappings: Mapping[str, str],
    ) -> ImportBundle:
        snapshot_id = bundle.snapshot.id
        claims: list[Claim] = []
        evidence: list[ClaimEvidence] = []
        warnings: list[ImportWarning] = []
        seen_claims: set[UUID] = set()

        for index, row in enumerate(records, start=2):
            normalized = _normalized_row(row)
            raw_disease = normalized["disease"]
            genes = _parse_genes(normalized["genes"])
            if not raw_disease or not genes:
                warnings.append(
                    ImportWarning(
                        code="skipped_row",
                        message=(f"Row {index} is missing a mapped trait CURIE or a gene symbol"),
                        source_record_id=normalized["study"] or str(index),
                    )
                )
                continue

            disease_curie = _extract_curie(raw_disease)
            if not disease_curie:
                warnings.append(
                    ImportWarning(
                        code="invalid_trait_curie",
                        message=f"Row {index} has an unparseable trait identifier: {raw_disease!r}",
                        source_record_id=normalized["study"] or str(index),
                    )
                )
                continue
            mapped = mondo_mappings.get(disease_curie)
            if mapped is not None:
                disease_curie = normalize_curie(mapped)
            elif not disease_curie.startswith("MONDO:"):
                warnings.append(
                    ImportWarning(
                        code="unmapped_trait_curie",
                        message=f"{disease_curie} has no exact Mondo join; kept as-is",
                        source_record_id=disease_curie,
                    )
                )

            for gene in genes:
                gene_curie = f"HGNC:{gene}"
                claim_id = claim_uuid(disease_curie, Predicate.ASSOCIATED_WITH_GENE, gene_curie)
                if claim_id not in seen_claims:
                    seen_claims.add(claim_id)
                    claims.append(
                        Claim(
                            id=claim_id,
                            subject_curie=disease_curie,
                            predicate=Predicate.ASSOCIATED_WITH_GENE,
                            object_curie=gene_curie,
                        )
                    )
                source_record_id = "|".join(
                    part
                    for part in (normalized["study"], normalized["snp"], gene, str(index))
                    if part
                )
                evidence.append(
                    ClaimEvidence(
                        id=claim_evidence_uuid(
                            claim_id,
                            snapshot_id,
                            EvidenceDirection.SUPPORTING,
                            source_record_id,
                        ),
                        claim_id=claim_id,
                        snapshot_id=snapshot_id,
                        direction=EvidenceDirection.SUPPORTING,
                        source_record_id=source_record_id,
                        evidence_type="gwas_association",
                        strength_label=normalized["p_value"],
                        source_evidence_code="gwas_catalog",
                        extraction_method="gwas-catalog-import",
                    )
                )

        return ImportBundle.build(
            bundle.snapshot,
            claims=claims,
            evidence=evidence,
            warnings=warnings,
        )


def _upstream_version(path: Path) -> str:
    return f"{path.stat().st_mtime_ns}"


def _read_records(path: Path) -> list[dict[str, Any]]:
    """Read TSV (header row, '#' comment lines allowed) or JSON records."""
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            return [row for row in payload if isinstance(row, dict)]
        if isinstance(payload, dict):
            for key in ("associations", "variants", "records", "data"):
                rows = payload.get(key)
                if isinstance(rows, list):
                    return [row for row in rows if isinstance(row, dict)]
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        data_lines = (line for line in handle if not line.startswith("#"))
        reader = csv.DictReader(data_lines, delimiter="\t")
        return [dict(row) for row in reader]


def _lookup(row: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    """Case-insensitive lookup across documented and normalized key names."""
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for key in keys:
        candidate = lowered.get(key.lower())
        if candidate is None:
            continue
        text = str(candidate).strip()
        if text:
            return text
    return ""


def _normalized_row(row: Mapping[str, Any]) -> dict[str, str]:
    return {
        "disease": _lookup(row, _DISEASE_KEYS),
        "genes": _lookup(row, _GENE_KEYS),
        "study": _lookup(row, _STUDY_KEYS),
        "snp": _lookup(row, _SNP_KEYS),
        "p_value": _lookup(row, _PVALUE_KEYS),
        "trait": _lookup(row, _TRAIT_KEYS),
    }


def _parse_genes(raw: str) -> list[str]:
    """Split a mapped/reported gene field into unique uppercase symbols."""
    genes: list[str] = []
    for chunk in raw.replace(";", ",").replace(" - ", ",").split(","):
        symbol = chunk.strip().upper()
        if not symbol or symbol.lower() in _NON_GENE_MARKERS:
            continue
        if symbol not in genes:
            genes.append(symbol)
    return genes


def _extract_curie(raw: str) -> str:
    """Turn a trait id or URI into a normalized CURIE ('' when impossible).

    Accepts ``MONDO:0007915``, ``MONDO_0007915``,
    ``http://purl.obolibrary.org/obo/MONDO_0007915`` and
    ``http://www.ebi.ac.uk/efo/EFO_0000685``.
    """
    value = raw.strip()
    if not value:
        return ""
    token = value.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1].strip()
    if not token:
        return ""
    if ":" not in token and "_" in token:
        prefix, local = token.split("_", 1)
        if prefix and local:
            token = f"{prefix}:{local}"
    try:
        return normalize_curie(token)
    except ValueError:
        return ""
