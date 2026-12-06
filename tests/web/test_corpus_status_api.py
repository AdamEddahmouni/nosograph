"""HTTP tests for corpus status API."""


def test_corpus_status_endpoint(client):
    resp = client.get("/api/system/corpus-status")
    assert resp.status_code == 200
    data = resp.json()
    assert "aggregate" in data
    assert "top_config_gaps" in data


def test_disease_info_model_fields(client):
    """Spot-check enriched fields on a single known disease via system stats."""
    resp = client.get("/api/system/diseases")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] >= 7
    sample = data["diseases"][0]
    for field in ("mondo_curie", "efo_id", "readiness_tier", "config_gaps"):
        assert field in sample


def test_corpus_status_filter_and_search(client):
    """Test filtering by tier, searching by name, and pagination."""
    resp = client.get("/api/system/corpus-status?tier=L3&limit=5")
    assert resp.status_code == 200
    data = resp.json()
    assert "diseases" in data
    assert "total_matching" in data
    for d in data["diseases"]:
        assert d["tier"].lower() == "l3"


def test_corpus_status_exposes_formal_curation_tiers(client):
    """Display tiers and their definitions come from the owned tier model."""
    resp = client.get("/api/system/corpus-status?limit=10")
    assert resp.status_code == 200
    data = resp.json()
    labels = {entry["tier"]: entry["label"] for entry in data["tier_legend"]}
    assert labels["scaffold"] == "Auto-generated scaffold"
    assert labels["ci_validated"] == "CI-validated core module"
    assert "curation_tier_counts" in data
    for row in data["diseases"]:
        assert row["curation_tier"] in labels
        assert row["tier_label"] == labels[row["curation_tier"]]
        assert row["tier_definition"]
        assert isinstance(row["ci_validated"], bool)


def test_corpus_status_filters_scaffold_and_ci_validated(client):
    resp = client.get("/api/system/corpus-status?tier=scaffold&limit=3")
    assert resp.status_code == 200
    scaffold = resp.json()
    assert scaffold["total_matching"] > 0
    assert all(d["curation_tier"] == "scaffold" for d in scaffold["diseases"])

    resp = client.get("/api/system/corpus-status?tier=ci_validated&limit=5")
    assert resp.status_code == 200
    ci = resp.json()
    assert ci["total_matching"] > 0
    assert all(d["ci_validated"] for d in ci["diseases"])
    assert any(d["disease_id"] == "ad" for d in ci["diseases"])


def test_corpus_status_default_sort_prioritizes_curated_modules(client):
    """The landing page shows curated/reference modules before scaffolds."""
    resp = client.get("/api/system/corpus-status?limit=25")
    assert resp.status_code == 200
    priority = {
        "ci_validated": 0,
        "L3": 1,
        "L2": 2,
        "L1": 3,
        "L0": 4,
        "scaffold": 5,
        "blocked": 6,
    }
    ranks = [priority[d["curation_tier"]] for d in resp.json()["diseases"]]
    assert ranks == sorted(ranks)

    # Test search
    resp_search = client.get("/api/system/corpus-status?search=leukemia")
    assert resp_search.status_code == 200
    data_s = resp_search.json()
    assert "diseases" in data_s
    assert any("leukemia" in (d["name"] + d["disease_id"]).lower() for d in data_s["diseases"])
