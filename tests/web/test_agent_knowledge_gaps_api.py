"""API tests for the knowledge-gap endpoints."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from med_research.biomed.repository import BiomedicalRepository
from med_research.web.dependencies_biomed import (
    get_biomedical_repository,
    reset_biomedical_repository,
)
from med_research.web.main import app

SLE = "MONDO:0007915"
RA = "MONDO:0008390"


def test_condition_knowledge_gaps_report_shape(client) -> None:
    response = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps")
    assert response.status_code == 200
    body = response.json()

    assert body["condition_curie"] == SLE
    assert body["condition_label"]
    assert body["status"] == "analyzed"
    assert body["total_gaps"] == body["filtered_gaps"]
    assert len(body["gaps"]) == min(body["limit"], body["total_gaps"])
    assert body["algorithm_id"] == "nosograph-knowledge-gaps"
    assert body["disclaimer"]["text"]
    assert body["coverage"]["claim_count"] >= 1
    assert body["coverage"]["evidence_count"] >= 1
    assert body["coverage"]["source_names"]
    assert set(body["counts_by_severity"]) == {"high", "medium", "low"}
    assert len(body["counts_by_category"]) == 8

    for gap in body["gaps"]:
        assert gap["category"] in body["counts_by_category"]
        assert gap["severity"] in {"high", "medium", "low"}
        assert gap["title"]
        assert gap["detail"]
        assert gap["suggested_action"]
        assert gap["condition_curie"] == SLE
        assert gap["metrics"]["claim_count"] >= 0


def test_condition_knowledge_gaps_filters(client) -> None:
    full = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps").json()
    low = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps?severity=low").json()

    assert all(gap["severity"] == "low" for gap in low["gaps"])
    assert low["filtered_gaps"] <= low["total_gaps"]
    # Counts always describe the unfiltered report.
    assert low["counts_by_severity"] == full["counts_by_severity"]

    filtered = client.get(
        f"/api/v1/conditions/{SLE}/knowledge-gaps",
        params={"category": "UNDERSPECIFIED_POPULATION"},
    ).json()
    assert all(gap["category"] == "UNDERSPECIFIED_POPULATION" for gap in filtered["gaps"])


def test_condition_knowledge_gaps_pagination(client) -> None:
    first = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps?limit=1&offset=0").json()
    assert first["total_gaps"] >= 2, "the seeded store must expose at least two gaps"
    assert len(first["gaps"]) == 1
    assert first["limit"] == 1
    assert first["offset"] == 0
    assert first["filtered_gaps"] == first["total_gaps"]

    second = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps?limit=1&offset=1").json()
    assert len(second["gaps"]) == 1
    assert second["gaps"][0]["gap_id"] != first["gaps"][0]["gap_id"]


def test_condition_knowledge_gaps_is_deterministic(client) -> None:
    first = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps").json()
    second = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps").json()
    assert first == second


def test_condition_knowledge_gaps_unknown_condition(client) -> None:
    response = client.get("/api/v1/conditions/MONDO:9999999/knowledge-gaps")
    assert response.status_code == 404


def test_condition_knowledge_gaps_invalid_curie(client) -> None:
    response = client.get("/api/v1/conditions/not-a-curie/knowledge-gaps")
    assert response.status_code == 422


def test_condition_knowledge_gaps_invalid_filter(client) -> None:
    response = client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps?category=NOT_A_CATEGORY")
    assert response.status_code == 422


def test_condition_knowledge_gaps_without_claims_is_explicit(client) -> None:
    # The MONDO fixture imports the root "disease" entity with no assertions.
    response = client.get("/api/v1/conditions/MONDO:0000001/knowledge-gaps")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_claims"
    assert body["total_gaps"] == 0
    assert body["gaps"] == []
    assert body["coverage"]["claim_count"] == 0


def test_knowledge_gap_cohort(client) -> None:
    response = client.get(
        "/api/v1/nosograph/knowledge-gaps",
        params=[("condition_curie", SLE), ("condition_curie", RA)],
    )
    assert response.status_code == 200
    body = response.json()

    assert body["condition_curies"] == [SLE, RA]
    assert len(body["reports"]) == 2
    assert body["algorithm_id"] == "nosograph-knowledge-gaps"
    assert isinstance(body["shared_categories"], list)
    for category, conditions in body["category_presence"].items():
        assert conditions == sorted(set(conditions))
        assert set(conditions) <= {SLE, RA}
        if category in body["shared_categories"]:
            assert conditions == [SLE, RA]


def test_knowledge_gap_cohort_unknown_condition(client) -> None:
    response = client.get(
        "/api/v1/nosograph/knowledge-gaps",
        params=[("condition_curie", SLE), ("condition_curie", "MONDO:9999999")],
    )
    assert response.status_code == 404


def test_knowledge_gap_cohort_rejects_too_many_conditions(client) -> None:
    params = [("condition_curie", f"MONDO:100000{i}") for i in range(6)]
    response = client.get("/api/v1/nosograph/knowledge-gaps", params=params)
    assert response.status_code == 422


@pytest.fixture
def uninitialized_gap_client(tmp_path) -> Any:
    reset_biomedical_repository()
    repository = BiomedicalRepository(tmp_path / "biomedical.sqlite3")
    assert not repository.is_schema_initialized()
    app.dependency_overrides[get_biomedical_repository] = lambda: repository
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_biomedical_repository, None)
    reset_biomedical_repository()


def test_condition_knowledge_gaps_requires_initialized_store(
    uninitialized_gap_client,
) -> None:
    response = uninitialized_gap_client.get(f"/api/v1/conditions/{SLE}/knowledge-gaps")
    assert response.status_code == 503
    body = response.json()
    assert body["error_type"] == "BiomedicalStoreNotReadyError"
    assert body["store_state"]["status"] == "uninitialized"
    assert "biomed init" in body["store_state"]["initialization_hint"]


def test_knowledge_gap_cohort_requires_initialized_store(uninitialized_gap_client) -> None:
    response = uninitialized_gap_client.get(
        "/api/v1/nosograph/knowledge-gaps",
        params=[("condition_curie", SLE)],
    )
    assert response.status_code == 503
    assert response.json()["error_type"] == "BiomedicalStoreNotReadyError"
