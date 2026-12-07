"""API tests for the disease-level phenotype evidence (Phenopacket-aligned) routes.

The seeded store imports MONDO, HPO, HPOA and the legacy SLE/RA projections, so
SLE carries one supporting and one contradictory HPOA phenotype assertion with
real snapshot provenance.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from med_research.biomed.imports.hpo import HpoOntologyAdapter
from med_research.biomed.imports.hpoa import HpoAnnotationAdapter
from med_research.biomed.imports.mondo import MondoAdapter
from med_research.biomed.imports.service import ImportService
from med_research.biomed.models import (
    Claim,
    ClaimEvidence,
    EvidenceDirection,
    Predicate,
    ResourcePolicy,
)
from med_research.biomed.repository import BiomedicalRepository
from med_research.web.dependencies_biomed import (
    get_biomedical_repository,
    reset_biomedical_repository,
)
from med_research.web.main import app

SLE = "MONDO:0007915"
ROOT = "MONDO:0000001"
HPO_FEVER = "HP:0001945"
HPO_THROMBOCYTOPENIA = "HP:0001873"
NOT_RECORDED = "NOT_RECORDED"
FIXTURES = Path("tests/fixtures/biomed")

#: Keys that would make the payload look like an observation of a real person.
FORBIDDEN_OBSERVATION_KEYS = frozenset(
    {
        "subject",
        "individual",
        "demographics",
        "sex",
        "gender",
        "age",
        "ageAtOnset",
        "ageAtLastEncounter",
        "biosamples",
        "measurements",
        "variants",
        "pedigree",
        "diseases",
        "medicalActions",
        "interpretations",
    }
)


def _walk_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            keys.add(key)
            keys |= _walk_keys(nested)
    elif isinstance(value, list):
        for item in value:
            keys |= _walk_keys(item)
    return keys


def _feature(bundle: dict[str, Any], hpo_id: str) -> dict[str, Any]:
    return next(item for item in bundle["phenotypic_features"] if item["hpo_id"] == hpo_id)


def test_condition_phenopacket_shape_and_directions(client) -> None:
    response = client.get(f"/api/v1/conditions/{SLE}/phenopacket")
    assert response.status_code == 200
    body = response.json()

    assert body["condition_curie"] == SLE
    condition = client.get(f"/api/v1/conditions/{SLE}").json()
    assert body["condition_label"] == condition["label"]
    assert body["status"] == "exported"
    assert body["claim_count"] == 2
    assert body["evidence_count"] == 2
    assert body["supporting_evidence_count"] == 1
    assert body["contradictory_evidence_count"] == 1
    assert body["unique_phenotype_count"] == 2
    assert body["skipped_claim_count"] == 0
    assert len(body["snapshot_ids"]) == 1
    assert body["disclaimer"]["text"]

    bundle = body["bundle"]
    assert bundle["disease"]["curie"] == SLE
    assert bundle["disease"]["label"] == condition["label"]
    assert bundle["export_scope"] == "disease_evidence"
    assert "not a conformant Phenopacket" in bundle["phenopacket_alignment"]
    assert bundle["provenance_summary"]["source_ids"] == ["hpoa"]
    assert bundle["provenance_summary"]["annotated_feature_count"] == 2

    fever = _feature(bundle, HPO_FEVER)
    assert fever["hpo_label"] == "Fever"
    assert fever["direction"] == "supporting"
    assert fever["frequency"] == "Very frequent"

    thrombocytopenia = _feature(bundle, HPO_THROMBOCYTOPENIA)
    assert thrombocytopenia["hpo_label"] == "Thrombocytopenia"
    assert thrombocytopenia["direction"] == "contradictory"
    assert thrombocytopenia["frequency"] == "Occasional"

    # Contradictory evidence is carried verbatim, never turned into exclusion.
    assert "excluded" not in thrombocytopenia
    assert any("not translated" in warning for warning in bundle["warnings"])


def test_condition_phenopacket_provenance_matches_store_snapshots(client) -> None:
    body = client.get(f"/api/v1/conditions/{SLE}/phenopacket").json()
    snapshots = client.get("/api/v1/snapshots", params={"resource": "hpoa"}).json()["items"]
    hpoa = next(item for item in snapshots if item["resource_name"] == "hpoa")

    assert body["snapshot_ids"] == [hpoa["id"]]
    for hpo_id in (HPO_FEVER, HPO_THROMBOCYTOPENIA):
        source = _feature(body["bundle"], hpo_id)["provenance"][0]
        assert source["source_id"] == "hpoa"
        assert source["source_record_id"].startswith("OMIM:152700|")
        assert source["version"] == hpoa["version"]
        assert source["checksum"] == hpoa["checksum"]
        # The fixture policy records no attribution: say so, do not invent one.
        assert source["attribution"] == NOT_RECORDED

    assert any(".attribution" in entry for entry in body["bundle"]["missing_fields"])


def test_condition_phenopacket_is_deterministic(client) -> None:
    first = client.get(f"/api/v1/conditions/{SLE}/phenopacket")
    second = client.get(f"/api/v1/conditions/{SLE}/phenopacket")

    assert first.status_code == second.status_code == 200
    assert first.text == second.text


def test_condition_phenopacket_export_is_canonical_attachment(client) -> None:
    response = client.get(f"/api/v1/conditions/{SLE}/phenopacket/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="nosograph-phenopacket-MONDO_0007915.json"'
    )

    parsed = json.loads(response.text)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert response.text == canonical + "\n"
    assert not response.text.endswith("\n\n")

    again = client.get(f"/api/v1/conditions/{SLE}/phenopacket/export")
    assert again.text == response.text


def test_condition_phenopacket_export_matches_the_json_resource(client) -> None:
    view = client.get(f"/api/v1/conditions/{SLE}/phenopacket").json()
    exported = json.loads(client.get(f"/api/v1/conditions/{SLE}/phenopacket/export").text)

    assert exported == view["bundle"]


def test_condition_phenopacket_never_contains_patient_observation_keys(client) -> None:
    body = client.get(f"/api/v1/conditions/{SLE}/phenopacket").json()
    exported = json.loads(client.get(f"/api/v1/conditions/{SLE}/phenopacket/export").text)

    assert _walk_keys(body["bundle"]) & FORBIDDEN_OBSERVATION_KEYS == set()
    assert _walk_keys(exported) & FORBIDDEN_OBSERVATION_KEYS == set()


def test_condition_phenopacket_without_claims_is_explicit_not_absence(client) -> None:
    response = client.get(f"/api/v1/conditions/{ROOT}/phenopacket")
    assert response.status_code == 200
    body = response.json()

    assert body["status"] == "no_phenotype_claims"
    assert body["claim_count"] == 0
    assert body["evidence_count"] == 0
    assert body["bundle"]["phenotypic_features"] == []
    assert body["bundle"]["disease"]["label"] == "disease"
    assert body["bundle"]["missing_fields"] == ["phenotypicFeatures"]
    assert any("rather than inferring absence" in warning for warning in body["bundle"]["warnings"])


def test_condition_phenopacket_unknown_condition(client) -> None:
    response = client.get("/api/v1/conditions/MONDO:9999999/phenopacket")
    assert response.status_code == 404

    export = client.get("/api/v1/conditions/MONDO:9999999/phenopacket/export")
    assert export.status_code == 404


def test_condition_phenopacket_invalid_curie(client) -> None:
    response = client.get("/api/v1/conditions/not-a-curie/phenopacket")
    assert response.status_code == 422


def test_condition_phenopacket_rejects_non_condition_entity(client) -> None:
    response = client.get(f"/api/v1/conditions/{HPO_FEVER}/phenopacket")
    assert response.status_code == 422
    assert "is not a condition" in response.json()["detail"]


def test_phenopacket_cohort_keeps_each_condition_explicit(client) -> None:
    response = client.get(
        "/api/v1/nosograph/phenopackets",
        params=[("condition_curie", SLE), ("condition_curie", ROOT)],
    )
    assert response.status_code == 200
    body = response.json()

    assert body["condition_curies"] == [SLE, ROOT]
    assert [item["condition_curie"] for item in body["bundles"]] == [SLE, ROOT]
    assert body["bundles"][0]["status"] == "exported"
    assert body["bundles"][1]["status"] == "no_phenotype_claims"
    assert body["conditions_without_phenotype_claims"] == [ROOT]
    assert body["total_claim_count"] == sum(item["claim_count"] for item in body["bundles"])
    assert body["total_evidence_count"] == sum(item["evidence_count"] for item in body["bundles"])
    assert body["snapshot_ids"] == sorted(
        {snapshot for item in body["bundles"] for snapshot in item["snapshot_ids"]}
    )
    assert body["disclaimer"]["text"]


def test_phenopacket_cohort_unknown_condition(client) -> None:
    response = client.get(
        "/api/v1/nosograph/phenopackets",
        params=[("condition_curie", SLE), ("condition_curie", "MONDO:9999999")],
    )
    assert response.status_code == 404


def test_phenopacket_cohort_rejects_too_many_conditions(client) -> None:
    params = [("condition_curie", f"MONDO:100000{i}") for i in range(6)]
    response = client.get("/api/v1/nosograph/phenopackets", params=params)
    assert response.status_code == 422
    assert "At most 5 conditions" in response.json()["detail"]


def test_phenopacket_cohort_requires_condition_param(client) -> None:
    response = client.get("/api/v1/nosograph/phenopackets")
    assert response.status_code == 422


@pytest.fixture
def uninitialized_phenopacket_client(tmp_path) -> Any:
    reset_biomedical_repository()
    repository = BiomedicalRepository(tmp_path / "biomedical.sqlite3")
    assert not repository.is_schema_initialized()
    app.dependency_overrides[get_biomedical_repository] = lambda: repository
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_biomedical_repository, None)
    reset_biomedical_repository()


def test_condition_phenopacket_requires_initialized_store(
    uninitialized_phenopacket_client,
) -> None:
    response = uninitialized_phenopacket_client.get(f"/api/v1/conditions/{SLE}/phenopacket")
    assert response.status_code == 503
    body = response.json()
    assert body["error_type"] == "BiomedicalStoreNotReadyError"
    assert body["store_state"]["status"] == "uninitialized"
    assert "biomed init" in body["store_state"]["initialization_hint"]


def _seed_repository(tmp_path, *, with_hpo_ontology: bool) -> BiomedicalRepository:
    """Import MONDO (+ optional HPO) and HPOA into a disposable store."""

    repository = BiomedicalRepository(tmp_path / "biomedical.sqlite3")
    repository.initialize()
    service = ImportService(repository)
    service.import_bundle(
        MondoAdapter().parse(
            FIXTURES / "mondo" / "minimal.json",
            policy=ResourcePolicy(
                resource_name="mondo",
                license_id="CC-BY-4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/",
                redistribution_policy="redistributable",
            ),
        )
    )
    if with_hpo_ontology:
        service.import_bundle(
            HpoOntologyAdapter().parse(
                FIXTURES / "hpo" / "minimal.json",
                policy=ResourcePolicy(
                    resource_name="hp",
                    license_id="custom",
                    license_url="https://hpo.jax.org/app/license",
                    redistribution_policy="user_supplied",
                ),
            )
        )
    service.import_bundle(
        HpoAnnotationAdapter().parse(
            FIXTURES / "hpoa" / "minimal.tsv",
            policy=ResourcePolicy(
                resource_name="hpoa",
                license_id="custom",
                license_url="https://hpo.jax.org/app/license",
                redistribution_policy="user_supplied",
            ),
            mondo_mappings={"OMIM:152700": SLE},
        )
    )
    return repository


@pytest.fixture
def client_without_hpo_ontology(tmp_path) -> Any:
    """A store with MONDO + HPOA but no HPO ontology labels."""

    reset_biomedical_repository()
    repository = _seed_repository(tmp_path, with_hpo_ontology=False)
    app.dependency_overrides[get_biomedical_repository] = lambda: repository
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_biomedical_repository, None)
    reset_biomedical_repository()


@pytest.fixture
def client_with_unrepresentable_claims(tmp_path) -> Any:
    """A seeded store plus claims the bundle format cannot represent."""

    reset_biomedical_repository()
    repository = _seed_repository(tmp_path, with_hpo_ontology=True)
    repository.add_claim(
        Claim(
            id=uuid4(),
            subject_curie=SLE,
            predicate=Predicate.HAS_PHENOTYPE,
            object_curie="GO:0008150",
        )
    )
    repository.add_claim(
        Claim(
            id=uuid4(),
            subject_curie=SLE,
            predicate=Predicate.HAS_PHENOTYPE,
            object_curie="HP:0000118",
        )
    )
    app.dependency_overrides[get_biomedical_repository] = lambda: repository
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_biomedical_repository, None)
    reset_biomedical_repository()


def test_condition_phenopacket_marks_absent_hpo_labels_not_recorded(
    client_without_hpo_ontology,
) -> None:
    body = client_without_hpo_ontology.get(f"/api/v1/conditions/{SLE}/phenopacket").json()

    fever = _feature(body["bundle"], HPO_FEVER)
    assert fever["hpo_label"] == NOT_RECORDED
    assert f"phenotypicFeatures[{HPO_FEVER}].hpo_label" in body["bundle"]["missing_fields"]
    assert body["bundle"]["disease"]["label"] == "systemic lupus erythematosus"


@pytest.fixture
def client_with_superseded_claim(tmp_path) -> Any:
    """A store where the HPOA fever claim was replaced by a newer claim."""

    reset_biomedical_repository()
    repository = _seed_repository(tmp_path, with_hpo_ontology=True)
    snapshot = repository.get_active_snapshot("hpoa")
    assert snapshot is not None
    original = next(
        item
        for item in repository.list_claims(SLE, predicate=Predicate.HAS_PHENOTYPE)
        if item.object_curie == HPO_FEVER
    )
    replacement_id = uuid4()
    repository.add_claim(
        Claim(
            id=replacement_id,
            subject_curie=SLE,
            predicate=Predicate.HAS_PHENOTYPE,
            object_curie=HPO_FEVER,
            supersedes_claim_id=original.claim.id,
        )
    )
    repository.add_claim_evidence(
        ClaimEvidence(
            id=uuid4(),
            claim_id=replacement_id,
            snapshot_id=snapshot.id,
            direction=EvidenceDirection.SUPPORTING,
            source_record_id="replacement|HP:0001945",
        )
    )
    app.dependency_overrides[get_biomedical_repository] = lambda: repository
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_biomedical_repository, None)
    reset_biomedical_repository()


def test_condition_phenopacket_skips_superseded_claims(
    client_with_superseded_claim,
) -> None:
    body = client_with_superseded_claim.get(f"/api/v1/conditions/{SLE}/phenopacket").json()

    assert body["claim_count"] == 3
    assert body["evidence_count"] == 2
    assert body["skipped_claim_count"] == 1
    assert any(
        "superseded or backed only by inactive snapshots" in warning
        for warning in body["bundle"]["warnings"]
    )

    fever = _feature(body["bundle"], HPO_FEVER)
    # The replacement claim has no frequency qualifier: say NOT_RECORDED, never 0.
    assert fever["frequency"] == NOT_RECORDED
    assert fever["provenance"][0]["source_record_id"] == "replacement|HP:0001945"
    assert f"phenotypicFeatures[{HPO_FEVER}].frequency" in body["bundle"]["missing_fields"]


def test_condition_phenopacket_reports_unrepresentable_claims(
    client_with_unrepresentable_claims,
) -> None:
    body = client_with_unrepresentable_claims.get(f"/api/v1/conditions/{SLE}/phenopacket").json()

    # The two real HPOA claims are exported; the extra claims are counted, not hidden.
    assert body["claim_count"] == 4
    assert body["evidence_count"] == 2
    assert body["skipped_claim_count"] == 2
    assert body["unique_phenotype_count"] == 2

    warnings = "\n".join(body["bundle"]["warnings"])
    assert "1 HAS_PHENOTYPE claim(s) with a non-HPO object were skipped" in warnings
    assert "1 HAS_PHENOTYPE claim(s) without an evidence record were skipped" in warnings
    assert {item["hpo_id"] for item in body["bundle"]["phenotypic_features"]} == {
        HPO_FEVER,
        HPO_THROMBOCYTOPENIA,
    }
