"""Cached client for the public PubChem PUG REST API.

Only public endpoints are used: no API key and no secrets. Requests are
rate-limited (PubChem asks clients to stay at or below five requests per
second) and every JSON response is cached on disk, so repeated runs and
offline runs never touch the network.

Gene symbols are resolved through the PUG REST gene domain (preferring the
human NCBI Gene record), compound names through the compound domain, and
bioactivities as *active* compounds per assay. PubChem's per-assay activity
tables can be tens of megabytes, so the client asks for the active CID list
only and records the outcome as ``active``.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import requests

from med_research.timeutil import utc_now

PUBCHEM_BASE_URL = "https://pubchem.ncbi.nlm.nih.gov"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MIN_INTERVAL_SECONDS = 0.2
DEFAULT_MAX_RETRIES = 3
HUMAN_TAXONOMY_ID = 9606

_COMPOUND_NAME_CHUNK = 50
_MAX_ASSAY_PROBES_PER_GENE = 25
_RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MISSING = object()


class PubChemError(RuntimeError):
    """Base error for PubChem client failures."""


class PubChemUnavailable(PubChemError):
    """The PubChem API could not be reached, or offline data is missing."""


@dataclass(frozen=True)
class PubChemGene:
    """A resolved gene target and the assays PubChem associates with it."""

    gene_id: int
    symbol: str
    assay_ids: tuple[int, ...]


@dataclass(frozen=True)
class PubChemBioactivity:
    """One active compound/assay/gene tuple in adapter-record shape."""

    aid: int
    cid: int
    cmpd_name: str
    gene_id: int
    gene_symbol: str
    activity: str

    def as_record(self) -> dict[str, Any]:
        return {
            "aid": self.aid,
            "cid": self.cid,
            "cmpd_name": self.cmpd_name,
            "gene_id": self.gene_id,
            "gene_symbol": self.gene_symbol,
            "activity": self.activity,
        }


class _RateLimiter:
    """Serialize requests and keep a minimum interval between them."""

    def __init__(self, min_interval: float) -> None:
        self._min_interval = max(0.0, min_interval)
        self._lock = threading.Lock()
        self._last_request = 0.0

    def wait(self) -> None:
        if self._min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            delay = self._last_request + self._min_interval - now
            if delay > 0:
                time.sleep(delay)
            self._last_request = time.monotonic()


class PubChemClient:
    """Rate-limited, disk-cached PubChem PUG REST client."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        min_interval: float = DEFAULT_MIN_INTERVAL_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        offline: bool = False,
        refresh: bool = False,
        base_url: str = PUBCHEM_BASE_URL,
        session: requests.Session | None = None,
    ) -> None:
        self._cache_dir = Path(cache_dir)
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._offline = offline
        self._refresh = refresh
        self._base_url = base_url.rstrip("/")
        self._limiter = _RateLimiter(min_interval)
        self._session = session if session is not None else requests.Session()
        self._owns_session = session is None

    def __enter__(self) -> PubChemClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_session:
            self._session.close()

    # -- public API -----------------------------------------------------

    def resolve_compound_cid(self, name: str) -> int | None:
        """Resolve a compound name to its first PubChem CID."""
        payload = self._request_json(f"/rest/pug/compound/name/{quote(name, safe='')}/cids/JSON")
        cids = _extract_identifier_list(payload, "CID")
        return cids[0] if cids else None

    def resolve_gene(self, symbol: str) -> PubChemGene | None:
        """Resolve a gene symbol to a human NCBI Gene id and its assay ids."""
        summary = self._request_json(
            f"/rest/pug/gene/genesymbol/{quote(symbol, safe='')}/summary/JSON"
        )
        gene_id = _human_gene_id(summary)
        if gene_id is None:
            return None
        return PubChemGene(
            gene_id=gene_id,
            symbol=symbol,
            assay_ids=tuple(self.assay_ids_for_gene(gene_id)),
        )

    def resolve_gene_id(self, symbol: str) -> int | None:
        """Resolve a gene symbol to a human NCBI Gene id."""
        gene = self.resolve_gene(symbol)
        return gene.gene_id if gene is not None else None

    def assay_ids_for_gene(self, gene_id: int) -> list[int]:
        """Return the PubChem assay ids attached to an NCBI Gene id."""
        payload = self._request_json(f"/rest/pug/gene/geneid/{gene_id}/aids/JSON")
        return _extract_aids(payload)

    def active_cids(self, aid: int) -> list[int]:
        """Return the compounds marked active in one assay."""
        payload = self._request_json(
            f"/rest/pug/assay/aid/{aid}/cids/JSON",
            params={"cids_type": "active"},
        )
        return _extract_information_ints(payload, "CID")

    def compound_names(self, cids: Iterable[int]) -> dict[int, str]:
        """Return IUPAC names for CIDs, batched to keep URLs short."""
        unique = sorted({int(cid) for cid in cids})
        names: dict[int, str] = {}
        for chunk in _chunks(unique, _COMPOUND_NAME_CHUNK):
            cid_list = ",".join(str(cid) for cid in chunk)
            payload = self._request_json(
                f"/rest/pug/compound/cid/{cid_list}/property/IUPACName/JSON"
            )
            if not payload:
                continue
            properties = (payload.get("PropertyTable") or {}).get("Properties") or []
            for item in properties:
                cid = item.get("CID")
                name = item.get("IUPACName")
                if isinstance(cid, int) and name:
                    names[cid] = str(name)
        return names

    def fetch_bioactivities(
        self,
        gene_symbols: Sequence[str],
        *,
        limit: int,
        max_assays_per_gene: int = 5,
        max_cids_per_assay: int = 10,
    ) -> list[PubChemBioactivity]:
        """Fetch bounded active-compound records for the given gene symbols."""
        if limit <= 0:
            return []
        pending: list[tuple[int, int, PubChemGene]] = []
        seen: set[tuple[int, int]] = set()
        for symbol in gene_symbols:
            if len(pending) >= limit:
                break
            gene = self.resolve_gene(symbol)
            if gene is None:
                continue
            contributing = 0
            probes = 0
            for aid in gene.assay_ids:
                if (
                    len(pending) >= limit
                    or contributing >= max_assays_per_gene
                    or probes >= _MAX_ASSAY_PROBES_PER_GENE
                ):
                    break
                probes += 1
                cids = self.active_cids(aid)
                if not cids:
                    continue
                contributing += 1
                for cid in cids[: max(0, max_cids_per_assay)]:
                    key = (aid, cid)
                    if key in seen:
                        continue
                    seen.add(key)
                    pending.append((aid, cid, gene))
                    if len(pending) >= limit:
                        break
        names = self.compound_names(cid for _, cid, _ in pending)
        return [
            PubChemBioactivity(
                aid=aid,
                cid=cid,
                cmpd_name=names.get(cid, f"PUBCHEM.COMPOUND:{cid}"),
                gene_id=gene.gene_id,
                gene_symbol=gene.symbol,
                activity="active",
            )
            for aid, cid, gene in pending
        ]

    # -- HTTP and cache -------------------------------------------------

    def _request_json(
        self,
        path: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        request_url = f"{self._base_url}{path}"
        if params:
            request_url = f"{request_url}?{urlencode(sorted(params.items()))}"
        cache_path = self._cache_path(request_url)
        if not self._refresh:
            cached = self._read_cache(cache_path)
            if cached is not _MISSING:
                return cached
        if self._offline:
            raise PubChemUnavailable(f"offline mode: no cached response for {request_url}")
        payload = self._fetch_json(request_url)
        self._write_cache(cache_path, request_url, payload)
        return payload

    def _fetch_json(self, request_url: str) -> dict[str, Any] | None:
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            try:
                response = self._session.get(
                    request_url,
                    timeout=self._timeout,
                    headers={"User-Agent": "NosoGraph PubChem client"},
                )
            except requests.RequestException as exc:
                last_error = exc
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise PubChemError(
                            f"PubChem returned a non-JSON response for {request_url}"
                        ) from exc
                    if not isinstance(payload, dict):
                        raise PubChemError(
                            f"PubChem returned an unexpected payload for {request_url}"
                        )
                    return payload
                if response.status_code == 404:
                    return None
                if response.status_code in _RETRY_STATUS_CODES and attempt < self._max_retries:
                    time.sleep(self._retry_delay(attempt, response))
                    continue
                raise PubChemUnavailable(
                    f"PubChem request failed with HTTP {response.status_code}: {request_url}"
                )
            if attempt < self._max_retries:
                time.sleep(min(5.0, 0.5 * (2**attempt)))
        raise PubChemUnavailable(
            f"PubChem request failed after {self._max_retries + 1} attempts: "
            f"{request_url} ({last_error})"
        )

    @staticmethod
    def _retry_delay(attempt: int, response: Any) -> float:
        retry_after = getattr(response, "headers", {}).get("Retry-After")
        if retry_after:
            try:
                return min(10.0, float(retry_after))
            except (TypeError, ValueError):
                pass
        return min(5.0, 0.5 * (2**attempt))

    def _cache_path(self, request_url: str) -> Path:
        digest = hashlib.sha256(request_url.encode("utf-8")).hexdigest()
        return self._cache_dir / digest[:2] / f"{digest}.json"

    def _read_cache(self, path: Path) -> Any:
        if not path.is_file():
            return _MISSING
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _MISSING
        if not isinstance(envelope, dict) or "payload" not in envelope:
            return _MISSING
        return envelope["payload"]

    def _write_cache(self, path: Path, request_url: str, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        envelope = {
            "url": request_url,
            "fetched_at": utc_now().isoformat(),
            "payload": payload,
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)


def _human_gene_id(payload: dict[str, Any] | None) -> int | None:
    """Return the human GeneID from a gene summary, else the first GeneID."""
    if not isinstance(payload, dict):
        return None
    summaries = (payload.get("GeneSummaries") or {}).get("GeneSummary") or []
    fallback: int | None = None
    for summary in summaries:
        if not isinstance(summary, dict):
            continue
        try:
            gene_id = int(summary.get("GeneID"))
        except (TypeError, ValueError):
            continue
        if fallback is None:
            fallback = gene_id
        if summary.get("TaxonomyID") == HUMAN_TAXONOMY_ID:
            return gene_id
    return fallback


def _extract_aids(payload: dict[str, Any] | None) -> list[int]:
    """Extract AIDs from gene-domain InformationList or IdentifierList."""
    return _extract_information_ints(payload, "AID")


def _extract_information_ints(payload: dict[str, Any] | None, key: str) -> list[int]:
    """Extract integer values from InformationList entries, then IdentifierList."""
    if not isinstance(payload, dict):
        return []
    result: list[int] = []
    information_list = payload.get("InformationList") or {}
    for item in information_list.get("Information") or []:
        if not isinstance(item, dict):
            continue
        for value in item.get(key) or []:
            try:
                result.append(int(value))
            except (TypeError, ValueError):
                continue
    if result:
        return sorted(set(result))
    return _extract_identifier_list(payload, key)


def _extract_identifier_list(payload: dict[str, Any] | None, key: str) -> list[int]:
    if not isinstance(payload, dict):
        return []
    identifier_list = payload.get("IdentifierList") or {}
    values = identifier_list.get(key) or []
    result: list[int] = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _chunks(values: Sequence[int], size: int) -> Iterable[Sequence[int]]:
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]
