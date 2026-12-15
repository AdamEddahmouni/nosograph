"""Fixture-backed tests for the cached OpenFDA client (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import requests

from med_research.biomed.openfda import (
    OpenFDAClient,
    OpenFDAError,
    OpenFDANotFoundError,
    OpenFDAOfflineError,
    OpenFDARateLimitError,
    parse_event_record,
    parse_label_record,
    parse_search_payload,
)

FIXTURES = Path("tests/fixtures/biomed/openfda")


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self) -> dict[str, Any]:
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload


class FakeSession:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any], float | None]] = []

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append((url, dict(params or {}), timeout))
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class ExplodingSession:
    def get(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("offline client must not perform HTTP requests")


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_parse_label_record_normalizes_fixture() -> None:
    record = parse_label_record(_load("label_search.json")["results"][0])
    assert record["drug_name"] == "HYDROXYCHLOROQUINE SULFATE"
    assert "systemic lupus erythematosus" in record["indication_text"].lower()
    assert record["report_id"] == "set-sle"
    assert record["record_type"] == "indication"
    assert record["pubchem_cid"] is None


def test_parse_label_record_prefers_generic_then_brand_name() -> None:
    payload = _load("label_search.json")
    brand_only = parse_label_record(payload["results"][2])
    assert brand_only["drug_name"] == "XREFDRUG"


def test_parse_event_record_normalizes_fixture() -> None:
    record = parse_event_record(_load("event_search.json")["results"][0])
    assert record["report_id"] == "1001"
    assert record["drug_name"] == "HYDROXYCHLOROQUINE"
    assert record["reactions"] == ["Systemic lupus erythematosus", "Headache"]
    assert record["record_type"] == "adverse_event"


def test_parse_search_payload_returns_results_and_raises_errors() -> None:
    payload = _load("label_search.json")
    assert len(parse_search_payload(payload)) == 4
    with pytest.raises(OpenFDANotFoundError):
        parse_search_payload({"error": {"code": "NOT_FOUND", "message": "No matches found!"}})
    with pytest.raises(OpenFDAError, match="boom"):
        parse_search_payload({"error": {"code": "SERVER_ERROR", "message": "boom"}})


def test_client_caches_and_offline_replays(tmp_path: Path) -> None:
    payload = _load("label_search.json")
    session = FakeSession([FakeResponse(payload=payload)])
    online = OpenFDAClient(cache_dir=tmp_path, session=session)  # type: ignore[arg-type]
    first = online.search_drug_labels(search="indications", limit=2, skip=0)
    assert first == payload["results"]
    assert list(tmp_path.glob("drug_label/*.json"))

    offline = OpenFDAClient(
        cache_dir=tmp_path,
        offline=True,
        session=ExplodingSession(),  # type: ignore[arg-type]
    )
    assert offline.search_drug_labels(search="indications", limit=2, skip=0) == first


def test_client_offline_cache_miss_raises(tmp_path: Path) -> None:
    client = OpenFDAClient(cache_dir=tmp_path / "empty", offline=True)
    with pytest.raises(OpenFDAOfflineError, match="No cached OpenFDA response"):
        client.search_drug_labels(search="indications", limit=2)


def test_client_retries_rate_limit_then_succeeds(tmp_path: Path) -> None:
    payload = _load("label_search.json")
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(status_code=429, headers={"Retry-After": "0"}),
            FakeResponse(payload=payload),
        ]
    )
    client = OpenFDAClient(
        cache_dir=tmp_path,
        session=session,  # type: ignore[arg-type]
        sleep=sleeps.append,
    )
    assert client.search_drug_labels(limit=2) == payload["results"]
    assert sleeps == [0.0]
    assert len(session.calls) == 2


def test_client_raises_rate_limit_after_retries(tmp_path: Path) -> None:
    sleeps: list[float] = []
    session = FakeSession([FakeResponse(status_code=429), FakeResponse(status_code=429)])
    client = OpenFDAClient(
        cache_dir=tmp_path,
        session=session,  # type: ignore[arg-type]
        sleep=sleeps.append,
        max_retries=1,
    )
    with pytest.raises(OpenFDARateLimitError, match="rate limit"):
        client.search_drug_labels(limit=2)
    assert sleeps == [1.0]


def test_client_404_is_not_found(tmp_path: Path) -> None:
    session = FakeSession([FakeResponse(status_code=404, text="no matches")])
    client = OpenFDAClient(cache_dir=tmp_path, session=session)  # type: ignore[arg-type]
    with pytest.raises(OpenFDANotFoundError):
        client.search_drug_labels(limit=2)


def test_client_timeout_is_reported(tmp_path: Path) -> None:
    session = FakeSession([requests.Timeout("slow")])
    client = OpenFDAClient(cache_dir=tmp_path, session=session)  # type: ignore[arg-type]
    with pytest.raises(OpenFDAError, match="timed out"):
        client.search_drug_labels(limit=2)


def test_client_rejects_out_of_range_page_size(tmp_path: Path) -> None:
    client = OpenFDAClient(cache_dir=tmp_path, offline=True)
    with pytest.raises(ValueError, match="limit"):
        client.search_drug_labels(limit=0)
