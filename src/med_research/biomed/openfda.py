"""Cached client for the public OpenFDA API (https://api.fda.gov).

OpenFDA is a public API and needs no key. Every successful response is cached
on disk, keyed by endpoint and query parameters, so repeated runs (and
``offline=True`` runs) never touch the network. The client covers the
``drug/label`` and ``drug/event`` endpoints and keeps the raw API payloads
available while also exposing small record parsers.

Rate limits are handled explicitly: HTTP 429 is retried with ``Retry-After``
when the API supplies it (exponential backoff otherwise) and finally raised as
:class:`OpenFDARateLimitError` with the public quota context. HTTP 404 from
OpenFDA means "no matches" and is raised as :class:`OpenFDANotFoundError`.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import requests

OPENFDA_BASE_URL = "https://api.fda.gov"
DEFAULT_CACHE_DIR = Path("src/data/openfda")
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 1000
DEFAULT_MAX_RETRIES = 3
_MAX_BACKOFF_SECONDS = 60.0

DRUG_LABEL_ENDPOINT = "drug/label"
DRUG_EVENT_ENDPOINT = "drug/event"


class OpenFDAError(RuntimeError):
    """Base error for OpenFDA client failures."""


class OpenFDANotFoundError(OpenFDAError):
    """OpenFDA returned HTTP 404, meaning the search matched no records."""


class OpenFDARateLimitError(OpenFDAError):
    """OpenFDA kept returning HTTP 429 after the configured retries."""


class OpenFDAOfflineError(OpenFDAError):
    """Offline mode was requested but the response is not in the cache."""


class OpenFDAClient:
    """Small cached client for the public OpenFDA API."""

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        offline: bool = False,
        base_url: str = OPENFDA_BASE_URL,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.timeout = timeout
        self.max_retries = max_retries
        self.offline = offline
        self.base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._sleep = sleep

    # ------------------------------------------------------------------ API
    def search_drug_labels(
        self,
        *,
        search: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        skip: int = 0,
    ) -> list[dict[str, Any]]:
        """Search the ``drug/label`` endpoint and return its result records."""
        return self.search(DRUG_LABEL_ENDPOINT, search=search, limit=limit, skip=skip)

    def search_drug_events(
        self,
        *,
        search: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        skip: int = 0,
    ) -> list[dict[str, Any]]:
        """Search the ``drug/event`` endpoint and return its result records."""
        return self.search(DRUG_EVENT_ENDPOINT, search=search, limit=limit, skip=skip)

    def search(
        self,
        endpoint: str,
        *,
        search: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        skip: int = 0,
    ) -> list[dict[str, Any]]:
        """Run one page query against ``endpoint`` and parse the response."""
        if not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if skip < 0:
            raise ValueError("skip must be >= 0")
        params: dict[str, Any] = {"limit": limit, "skip": skip}
        if search:
            params["search"] = search
        payload = self._get(endpoint, params)
        return parse_search_payload(payload)

    # --------------------------------------------------------------- caching
    def cache_path(self, endpoint: str, params: Mapping[str, Any]) -> Path:
        """Return the deterministic cache path for one request."""
        key = json.dumps(
            {"endpoint": endpoint, "params": dict(sorted(params.items()))},
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / endpoint.replace("/", "_") / f"{digest}.json"

    def _read_cache(self, path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OpenFDAError(f"Cached OpenFDA response at {path} is unreadable: {exc}") from exc
        if not isinstance(payload, dict):
            raise OpenFDAError(f"Cached OpenFDA response at {path} is not a JSON object")
        return payload

    def _write_cache(self, path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)

    # ----------------------------------------------------------------- HTTP
    def _get(self, endpoint: str, params: Mapping[str, Any]) -> dict[str, Any]:
        cache_path = self.cache_path(endpoint, params)
        if self.offline:
            cached = self._read_cache(cache_path)
            if cached is None:
                raise OpenFDAOfflineError(
                    f"No cached OpenFDA response for {endpoint} {dict(params)} at {cache_path}. "
                    "Run once online to fill the cache."
                )
            return cached
        payload = self._request_with_retries(endpoint, params)
        self._write_cache(cache_path, payload)
        return payload

    def _request_with_retries(
        self,
        endpoint: str,
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{endpoint}.json"
        for attempt in range(self.max_retries + 1):
            try:
                response = self._session.get(url, params=params, timeout=self.timeout)
            except requests.Timeout as exc:
                raise OpenFDAError(
                    f"OpenFDA request timed out after {self.timeout:g}s: {url}"
                ) from exc
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    self._sleep(self._backoff(attempt))
                    continue
                raise OpenFDAError(f"OpenFDA request failed: {exc}") from exc

            status = response.status_code
            if status == 404:
                raise OpenFDANotFoundError(
                    f"OpenFDA returned no matches for {endpoint} {dict(params)}"
                )
            if status == 429:
                if attempt >= self.max_retries:
                    raise OpenFDARateLimitError(
                        "OpenFDA rate limit hit (HTTP 429) after "
                        f"{self.max_retries} retries. The keyless public API allows roughly "
                        "240 requests/minute and 1000 requests/day; wait before re-running. "
                        "Responses already fetched are cached under "
                        f"{self.cache_dir}."
                    )
                self._sleep(self._retry_delay(response, attempt))
                continue
            if status in {500, 502, 503, 504} and attempt < self.max_retries:
                self._sleep(self._backoff(attempt))
                continue
            if status >= 400:
                detail = str(getattr(response, "text", ""))[:300]
                raise OpenFDAError(f"OpenFDA returned HTTP {status}: {detail}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise OpenFDAError("OpenFDA returned a non-JSON response") from exc
            if not isinstance(payload, dict):
                raise OpenFDAError("OpenFDA returned a non-object JSON payload")
            return payload
        raise OpenFDAError("OpenFDA request exhausted its retries")  # pragma: no cover

    def _retry_delay(self, response: Any, attempt: int) -> float:
        retry_after = getattr(response, "headers", {}).get("Retry-After")
        if retry_after is not None:
            try:
                return max(0.0, float(retry_after))
            except (TypeError, ValueError):
                pass
        return self._backoff(attempt)

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(_MAX_BACKOFF_SECONDS, float(2**attempt))


# ---------------------------------------------------------------- parsing
def parse_search_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the ``results`` list of an OpenFDA payload, raising API errors."""
    error = payload.get("error")
    if isinstance(error, Mapping):
        message = str(error.get("message") or error.get("code") or "OpenFDA error")
        if str(error.get("code", "")).upper() == "NOT_FOUND":
            raise OpenFDANotFoundError(message)
        raise OpenFDAError(message)
    results = payload.get("results")
    if results is None:
        return []
    if not isinstance(results, list):
        raise OpenFDAError("OpenFDA payload 'results' is not a list")
    return [item for item in results if isinstance(item, dict)]


def parse_label_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one ``drug/label`` result without interpreting its text."""
    openfda = record.get("openfda")
    openfda = openfda if isinstance(openfda, Mapping) else {}
    drug_name = (
        _first_string(openfda.get("generic_name"))
        or _first_string(openfda.get("brand_name"))
        or _first_string(openfda.get("substance_name"))
        or _first_string(record.get("active_ingredient"))
        or ""
    )
    return {
        "drug_name": drug_name,
        "pubchem_cid": None,
        "indication_text": " ".join(_string_list(record.get("indications_and_usage"))),
        "report_id": str(record.get("set_id") or record.get("id") or ""),
        "record_type": "indication",
    }


def parse_event_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one ``drug/event`` report without interpreting its terms."""
    patient = record.get("patient")
    patient = patient if isinstance(patient, Mapping) else {}
    drug_name = ""
    for drug in _mapping_list(patient.get("drug")):
        openfda = drug.get("openfda")
        openfda = openfda if isinstance(openfda, Mapping) else {}
        drug_name = (
            _first_string(drug.get("medicinalproduct"))
            or _first_string(openfda.get("generic_name"))
            or _first_string(drug.get("substance_name"))
        )
        if drug_name:
            break
    reactions: list[str] = []
    for reaction in _mapping_list(patient.get("reaction")):
        term = str(reaction.get("reactionmeddrapt") or "").strip()
        if term:
            reactions.append(term)
    return {
        "drug_name": drug_name,
        "pubchem_cid": None,
        "reactions": reactions,
        "report_id": str(record.get("safetyreportid") or record.get("receivedate") or ""),
        "record_type": "adverse_event",
    }


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _first_string(value: Any) -> str:
    values = _string_list(value)
    return values[0] if values else ""


def _mapping_list(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]
