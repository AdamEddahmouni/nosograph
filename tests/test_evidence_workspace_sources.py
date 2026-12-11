import pytest

from med_research.pipeline.evidence_workspace.schemas import ResearchRequest
from med_research.pipeline.evidence_workspace.sources import ClinicalTrialsSource, PubMedSource

pytestmark = pytest.mark.unit


def test_pubmed_source_normalizes_fixture_record():
    source = PubMedSource(
        lambda query, limit: [
            {
                "id": "123",
                "title": "JAK intervention in SLE",
                "abstract": "Baricitinib targets JAK1.",
                "year": "2024",
                "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
                "doi": "10.1000/jak",
            }
        ]
    )

    result = source.search(ResearchRequest(disease_id="sle", question="JAK interventions"), ["JAK"])

    assert result.status.status == "ok"
    assert result.records[0].native_id == "123"
    assert result.records[0].source == "pubmed"
    assert result.records[0].published_date.year == 2024
    assert result.records[0].doi == "10.1000/jak"


def test_clinical_trials_failure_isolated_at_source_boundary():
    source = ClinicalTrialsSource(
        lambda query, limit: (_ for _ in ()).throw(RuntimeError("offline"))
    )

    result = source.search(ResearchRequest(disease_id="sle", question="JAK interventions"), ["JAK"])

    assert result.records == []
    assert result.status.status == "error"
    assert "offline" in result.status.warning


def test_fetch_gwas_live_uses_rest_v2(monkeypatch):
    import requests

    captured: dict = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "_embedded": {
                    "studies": [
                        {
                            "accession_id": "GCST1",
                            "disease_trait": "systemic lupus erythematosus",
                            "pubmed_id": 42,
                            "efo_traits": [{"efo_id": "MONDO_0007915"}],
                        }
                    ]
                }
            }

    def fake_get(url, params=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        return FakeResponse()

    monkeypatch.setattr(requests, "get", fake_get)
    from med_research.pipeline.evidence_workspace.sources import _fetch_gwas_live

    studies = _fetch_gwas_live("lupus", 5)

    assert captured["url"].endswith("/v2/studies")
    assert captured["params"]["disease_trait"] == "lupus"
    assert studies == [
        {
            "accessionId": "GCST1",
            "title": "systemic lupus erythematosus",
            "publicationInfo": {"pubmedId": "42"},
            "diseaseTrait": "systemic lupus erythematosus",
            "efoTraitIds": ["MONDO_0007915"],
        }
    ]
