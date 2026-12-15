"""Unit tests for PubChemImportAdapter."""

from __future__ import annotations

from pathlib import Path

from med_research.biomed.imports.pubchem_adapter import PubChemImportAdapter
from med_research.biomed.imports.service import ImportService
from med_research.biomed.models import EntityType, Predicate, ResourcePolicy
from med_research.biomed.repository import BiomedicalRepository

FIXTURE = Path("tests/fixtures/biomed/pubchem_sample.json")


def _policy() -> ResourcePolicy:
    return ResourcePolicy(resource_name="pubchem", redistribution_policy="permitted")


def test_pubchem_adapter_parses_records() -> None:
    bundle = PubChemImportAdapter().parse(FIXTURE, _policy(), version="2026.1")

    assert bundle.snapshot.resource_name == "pubchem"
    assert bundle.snapshot.version == "2026.1"
    assert bundle.counts.claims == 3
    assert bundle.counts.evidence == 3

    curies = {entity.primary_curie for entity in bundle.entities}
    assert "PUBCHEM.COMPOUND:2244" in curies
    assert "PUBCHEM.COMPOUND:3672" in curies
    assert "NCBIGene:7157" in curies
    assert "NCBIGene:1956" in curies

    claims = {(claim.subject_curie, claim.predicate, claim.object_curie) for claim in bundle.claims}
    assert ("PUBCHEM.COMPOUND:2244", Predicate.TREATED_BY, "NCBIGene:7157") in claims
    assert ("PUBCHEM.COMPOUND:3672", Predicate.TREATED_BY, "NCBIGene:7157") in claims
    assert ("PUBCHEM.COMPOUND:2244", Predicate.TREATED_BY, "NCBIGene:1956") in claims

    labels = {revision.entity_id: revision.label for revision in bundle.revisions}
    assert "aspirin" in labels.values()
    assert "TP53" in labels.values()


def test_pubchem_import_roundtrip(repository: BiomedicalRepository) -> None:
    bundle = PubChemImportAdapter().parse(FIXTURE, _policy())
    report = ImportService(repository).import_bundle(bundle, activate=True)

    assert report.resource_name == "pubchem"
    assert report.counts.claims == 3
    assert repository.get_active_snapshot("pubchem") is not None

    stored = repository.get_entity("PUBCHEM.COMPOUND:2244")
    assert stored is not None
    assert stored.entity.entity_type == EntityType.INTERVENTION
    assert stored.revision is not None
    assert stored.revision.label == "aspirin"

    target_matches = repository.search_entities("TP53")
    assert any(
        item.entity.primary_curie.upper() == "NCBIGENE:7157" for item in target_matches.items
    )
