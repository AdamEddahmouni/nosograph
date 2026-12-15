"""Offline unit tests for the PubChem PUG REST client."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from med_research.biomed.pubchem import PubChemClient, PubChemUnavailable

FIXTURES = Path("tests/fixtures/pubchem")


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeResponse:
    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self) -> dict[str, Any]:
        if self._payload is None:
            raise ValueError("response has no JSON body")
        return self._payload


class FakeSession:
    """Return canned responses keyed by a URL fragment."""

    def __init__(self, responses: list[tuple[str, FakeResponse]] | None = None) -> None:
        self.responses = responses or []
        self.urls: list[str] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.urls.append(url)
        for fragment, response in self.responses:
            if fragment in url:
                return response
        return FakeResponse({}, status_code=404)


def _client(tmp_path: Path, session: FakeSession, **kwargs: Any) -> PubChemClient:
    return PubChemClient(
        tmp_path / "cache",
        session=session,  # type: ignore[arg-type]
        min_interval=0.0,
        **kwargs,
    )


def test_compound_cid_resolution_is_cached(tmp_path: Path) -> None:
    session = FakeSession(
        [
            (
                "/compound/name/aspirin/cids/JSON",
                FakeResponse({"IdentifierList": {"CID": [2244]}}),
            )
        ]
    )
    with _client(tmp_path, session) as client:
        assert client.resolve_compound_cid("aspirin") == 2244
    assert len(session.urls) == 1

    offline_session = FakeSession([])
    with _client(tmp_path, offline_session, offline=True) as client:
        assert client.resolve_compound_cid("aspirin") == 2244
    assert offline_session.urls == []


def test_resolve_gene_prefers_human_gene_id(tmp_path: Path) -> None:
    session = FakeSession(
        [
            (
                "/gene/genesymbol/TP53/summary/JSON",
                FakeResponse(_fixture("gene_TP53_summary.json")),
            ),
            (
                "/gene/geneid/7157/aids/JSON",
                FakeResponse(_fixture("gene_7157_aids.json")),
            ),
        ]
    )
    with _client(tmp_path, session) as client:
        gene = client.resolve_gene("TP53")

    assert gene is not None
    assert gene.gene_id == 7157
    assert gene.symbol == "TP53"
    assert gene.assay_ids == (902, 903)


def test_unknown_gene_returns_none(tmp_path: Path) -> None:
    with _client(tmp_path, FakeSession([])) as client:
        assert client.resolve_gene("NOT-A-REAL-GENE") is None


def test_fetch_bioactivities_is_bounded_and_uses_active_cids(tmp_path: Path) -> None:
    session = FakeSession(
        [
            (
                "/gene/genesymbol/TP53/summary/JSON",
                FakeResponse(_fixture("gene_TP53_summary.json")),
            ),
            (
                "/gene/geneid/7157/aids/JSON",
                FakeResponse(_fixture("gene_7157_aids.json")),
            ),
            (
                "/assay/aid/902/cids/JSON",
                FakeResponse(_fixture("assay_902_active_cids.json")),
            ),
            (
                "/compound/cid/",
                FakeResponse(_fixture("compound_names.json")),
            ),
        ]
    )
    with _client(tmp_path, session) as client:
        records = client.fetch_bioactivities(
            ["TP53"],
            limit=2,
            max_assays_per_gene=1,
            max_cids_per_assay=3,
        )

    assert [record.cid for record in records] == [2244, 3672]
    assert {record.activity for record in records} == {"active"}
    assert {record.gene_id for record in records} == {7157}
    assert {record.gene_symbol for record in records} == {"TP53"}
    assert records[0].cmpd_name == "2-acetoxybenzoic acid"
    assert records[1].cmpd_name == "2-(4-isobutylphenyl)propanoic acid"


def test_fetch_bioactivities_names_fall_back_to_cid(tmp_path: Path) -> None:
    session = FakeSession(
        [
            (
                "/gene/genesymbol/TP53/summary/JSON",
                FakeResponse(_fixture("gene_TP53_summary.json")),
            ),
            (
                "/gene/geneid/7157/aids/JSON",
                FakeResponse(_fixture("gene_7157_aids.json")),
            ),
            (
                "/assay/aid/902/cids/JSON",
                FakeResponse({"IdentifierList": {"CID": [9999]}}),
            ),
            (
                "/compound/cid/",
                FakeResponse({"PropertyTable": {"Properties": []}}),
            ),
        ]
    )
    with _client(tmp_path, session) as client:
        records = client.fetch_bioactivities(["TP53"], limit=1, max_assays_per_gene=1)

    assert len(records) == 1
    assert records[0].cmpd_name == "PUBCHEM.COMPOUND:9999"


def test_offline_without_cache_raises(tmp_path: Path) -> None:
    with (
        _client(tmp_path, FakeSession([]), offline=True) as client,
        pytest.raises(PubChemUnavailable, match="offline mode"),
    ):
        client.resolve_compound_cid("aspirin")
