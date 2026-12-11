"""PubMed literature-corpus import adapter.

Consumes a *controlled persistent PubMed corpus snapshot* -- the JSON artifact
the literature pipeline persists after retrieval -- and turns it into
gene-disease claims. Retrieval and gene extraction stay upstream (the
literature miner owns them); this adapter only normalizes an already-extracted
corpus so the sync lifecycle can version, checksum and diff it.

Artifact shape::

    {
      "release": "2026-11-01",
      "diseases": {
        "sle": {
          "mondo_id": "MONDO:0007915",
          "disease_name": "Systemic lupus erythematosus",
          "articles": [
            {"pmid": "26502338", "title": "...", "journal": "Nat Genet",
             "year": 2015, "genes": ["STAT4", "IRF5"]}
          ]
        }
      }
    }

Each unique ``(condition, gene)`` pair becomes one ``ASSOCIATED_WITH_GENE``
claim; each article that mentions the gene becomes supporting evidence whose
``source_record_id`` is the PMID. Articles without a ``genes`` list contribute
no claims (a ``skipped_article_no_genes`` warning is recorded).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from med_research.biomed.errors import BiomedicalValidationError
from med_research.biomed.identifiers import (
    claim_evidence_uuid,
    claim_uuid,
    entity_revision_uuid,
    entity_uuid,
    normalize_curie,
)
from med_research.biomed.imports.models import ImportBundle, ImportWarning
from med_research.biomed.models import (
    Claim,
    ClaimEvidence,
    Entity,
    EntityRevision,
    EntityType,
    EvidenceDirection,
    Predicate,
    ResourcePolicy,
)


class PubMedCorpusAdapter:
    """Adapter for a persisted PubMed corpus snapshot with extracted gene mentions."""

    resource_name = "pubmed"
    supported_formats = ("json",)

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
            artifact_format="json",
            namespace_prefix="PubMed",
            name="PubMed Literature Corpus",
        )
        payload = _load_payload(path)
        return self._populate(bundle, payload, dict(mondo_mappings or {}))

    def _populate(
        self,
        bundle: ImportBundle,
        payload: dict[str, Any],
        mondo_mappings: Mapping[str, str],
    ) -> ImportBundle:
        snapshot_id = bundle.snapshot.id
        diseases = payload.get("diseases")
        if not isinstance(diseases, dict):
            raise BiomedicalValidationError(
                "PubMed corpus must be an object with a 'diseases' mapping"
            )

        entities: dict[str, Entity] = {}
        revisions: list[EntityRevision] = []
        claims: list[Claim] = []
        evidence: list[ClaimEvidence] = []
        warnings: list[ImportWarning] = []
        seen_claims: set[Any] = set()

        for disease_key in sorted(diseases):
            entry = diseases[disease_key]
            if not isinstance(entry, dict):
                warnings.append(
                    ImportWarning(
                        code="invalid_disease_entry",
                        message=f"Corpus entry {disease_key!r} is not an object",
                        source_record_id=str(disease_key),
                    )
                )
                continue
            raw_curie = str(entry.get("mondo_id") or entry.get("disease_curie") or "").strip()
            condition_curie = _condition_curie(raw_curie, mondo_mappings)
            if condition_curie is None:
                warnings.append(
                    ImportWarning(
                        code="unresolved_disease_mapping",
                        message=f"{disease_key!r} has no usable disease CURIE ({raw_curie!r})",
                        source_record_id=str(disease_key),
                    )
                )
                continue
            disease_name = str(entry.get("disease_name") or disease_key)
            condition_entity = _ensure_entity(
                entities,
                revisions,
                snapshot_id,
                EntityType.CONDITION,
                condition_curie,
                disease_name,
            )

            articles = entry.get("articles") or []
            if not isinstance(articles, list):
                continue
            for article in articles:
                if not isinstance(article, dict):
                    continue
                pmid = str(article.get("pmid") or article.get("id") or "").strip()
                genes = _article_genes(article)
                if not genes:
                    warnings.append(
                        ImportWarning(
                            code="skipped_article_no_genes",
                            message="Article has no extracted gene mentions",
                            source_record_id=pmid,
                        )
                    )
                    continue
                for gene in genes:
                    gene_curie = f"HGNC:{gene}"
                    _ensure_entity(
                        entities,
                        revisions,
                        snapshot_id,
                        EntityType.GENE,
                        gene_curie,
                        gene,
                    )
                    claim_id = claim_uuid(
                        condition_entity.primary_curie,
                        Predicate.ASSOCIATED_WITH_GENE,
                        gene_curie,
                    )
                    if claim_id not in seen_claims:
                        seen_claims.add(claim_id)
                        claims.append(
                            Claim(
                                id=claim_id,
                                subject_curie=condition_entity.primary_curie,
                                predicate=Predicate.ASSOCIATED_WITH_GENE,
                                object_curie=gene_curie,
                            )
                        )
                    source_record_id = f"PMID:{pmid}" if pmid else gene_curie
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
                            evidence_type="literature_cooccurrence",
                            strength_label=_strength_label(article),
                            extraction_method="pubmed-corpus-import",
                        )
                    )

        return ImportBundle.build(
            bundle.snapshot,
            entities=list(entities.values()),
            revisions=revisions,
            claims=claims,
            evidence=evidence,
            warnings=warnings,
        )


def _upstream_version(path: Path) -> str:
    return f"{path.stat().st_mtime_ns}"


def _load_payload(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BiomedicalValidationError(f"Invalid JSON in PubMed corpus: {exc}") from exc
    if not isinstance(payload, dict):
        raise BiomedicalValidationError("PubMed corpus snapshot must be a JSON object")
    return payload


def _condition_curie(raw: str, mondo_mappings: Mapping[str, str]) -> str | None:
    if not raw:
        return None
    try:
        curie = normalize_curie(raw.upper().replace("_", ":"))
    except ValueError:
        return None
    mapped = mondo_mappings.get(curie)
    if mapped is not None:
        try:
            return normalize_curie(mapped)
        except ValueError:
            return None
    return curie


def _article_genes(article: dict[str, Any]) -> list[str]:
    raw = article.get("genes") or []
    if not isinstance(raw, list):
        return []
    genes: list[str] = []
    for item in raw:
        symbol = str(item or "").strip().upper()
        if symbol and symbol not in genes:
            genes.append(symbol)
    return genes


def _strength_label(article: dict[str, Any]) -> str:
    journal = str(article.get("journal") or "").strip()
    year = str(article.get("year") or "").strip()
    return " ".join(part for part in (journal, year) if part)


def _ensure_entity(
    entities: dict[str, Entity],
    revisions: list[EntityRevision],
    snapshot_id: Any,
    entity_type: EntityType,
    curie: str,
    label: str,
) -> Entity:
    existing = entities.get(curie)
    if existing is not None:
        return existing
    entity_id = entity_uuid(entity_type, curie)
    entity = Entity(
        id=entity_id,
        primary_curie=curie,
        entity_type=entity_type,
        canonical_name=label,
        created_in_snapshot_id=snapshot_id,
    )
    entities[curie] = entity
    revisions.append(
        EntityRevision(
            id=entity_revision_uuid(entity_id, snapshot_id),
            entity_id=entity_id,
            snapshot_id=snapshot_id,
            label=label,
            source_record_id=curie,
        )
    )
    return entity
