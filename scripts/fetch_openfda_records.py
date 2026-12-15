#!/usr/bin/env python3
"""Fetch OpenFDA drug records and map their conditions to MONDO CURIEs.

The script turns public OpenFDA ``drug/label`` indications (and, optionally,
``drug/event`` reaction terms) into the JSON shape consumed by
:class:`med_research.biomed.imports.openfda_adapter.OpenFDAImportAdapter`::

    {"drug_name": ..., "pubchem_cid": ..., "condition_curie": ...,
     "condition_name": ..., "report_id": ..., "record_type": ...}

Condition resolution uses only local, deterministic evidence:

1. exact disease-name matches in the NosoGraph disease registry
   (``src/med_research/diseases/disease_registry.json``), normalized for case,
   accents and punctuation, preferring the longest whole-name match; and
2. identifiers found in the text (UMLS / MedGen / OMIM) inverted from the
   MONDO cross-references stored in the local biomedical SQLite store.

A record whose condition cannot be resolved is skipped and counted. No CURIE is
ever invented, and ambiguous names/xrefs are not guessed.

Responses are cached under ``src/data/openfda/`` (gitignored); ``--offline``
replays only the cache. ``--validate`` imports the generated bundle into a
TEMPORARY SQLite store with ``OpenFDAImportAdapter`` and never touches
``data/biomedical.sqlite3``.

Usage::

    python scripts/fetch_openfda_records.py --limit 1000
    python scripts/fetch_openfda_records.py --endpoint event --search 'patient.reaction.reactionmeddrapt:"Lupus"'
    python scripts/fetch_openfda_records.py --offline --validate
"""

from __future__ import annotations

import argparse
import gc
import json
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from med_research.biomed.openfda import (
    DEFAULT_CACHE_DIR,
    DEFAULT_MAX_RETRIES,
    DEFAULT_PAGE_SIZE,
    DEFAULT_TIMEOUT_SECONDS,
    DRUG_EVENT_ENDPOINT,
    DRUG_LABEL_ENDPOINT,
    MAX_PAGE_SIZE,
    OpenFDAClient,
    OpenFDAError,
    OpenFDANotFoundError,
    parse_event_record,
    parse_label_record,
)

DEFAULT_REGISTRY_PATH = Path("src/med_research/diseases/disease_registry.json")
DEFAULT_DB_PATH = Path("data/biomedical.sqlite3")
DEFAULT_LIMIT = 1000
MAX_SKIP = 25000
XREF_PREFIXES: tuple[str, ...] = ("UMLS", "MEDGEN", "OMIM")

DEFAULT_SEARCH: dict[str, str] = {
    "label": "_exists_:indications_and_usage",
    "event": "_exists_:patient.reaction.reactionmeddrapt",
}

_XREF_IN_TEXT = re.compile(
    r"\b(UMLS|MEDGEN|OMIM)\s*[:_]?\s*([A-Za-z]?\d{4,})\b",
    re.IGNORECASE,
)


# --------------------------------------------------------------- normalizing
def normalize_condition_name(value: str) -> str:
    """Casefold, strip accents/punctuation and collapse whitespace."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    without_possessive = re.sub(r"['\u2019]s\b", "", without_accents, flags=re.IGNORECASE)
    folded = without_possessive.casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", folded).split())


# -------------------------------------------------------------- name index
@dataclass(frozen=True)
class NameMatch:
    curie: str
    label: str
    matched_text: str
    start: int
    end: int
    token_count: int


class DiseaseNameIndex:
    """Exact whole-name matcher over registry disease names."""

    def __init__(self, entries: Iterable[tuple[str, str]]) -> None:
        grouped: dict[str, set[str]] = defaultdict(set)
        labels: dict[str, str] = {}
        labels_by_curie: dict[str, str] = {}
        for name, curie in entries:
            normalized = normalize_condition_name(name)
            if not normalized or not curie:
                continue
            grouped[normalized].add(curie)
            labels.setdefault(normalized, name)
            labels_by_curie.setdefault(curie, name)
        self.labels_by_curie = labels_by_curie
        self.ambiguous_names = 0
        self._by_first_token: dict[str, list[tuple[tuple[str, ...], str, str]]] = defaultdict(list)
        for normalized, curies in grouped.items():
            if len(curies) > 1:
                self.ambiguous_names += 1
                continue
            curie = next(iter(curies))
            tokens = tuple(normalized.split())
            self._by_first_token[tokens[0]].append((tokens, curie, labels[normalized]))
        for candidates in self._by_first_token.values():
            candidates.sort(key=lambda item: len(item[0]), reverse=True)

    @property
    def size(self) -> int:
        return sum(len(candidates) for candidates in self._by_first_token.values())

    def find(self, text: str) -> list[NameMatch]:
        tokens = normalize_condition_name(text).split()
        candidates: list[NameMatch] = []
        for start, token in enumerate(tokens):
            for name_tokens, curie, label in self._by_first_token.get(token, ()):
                end = start + len(name_tokens)
                if end > len(tokens) or tuple(tokens[start:end]) != name_tokens:
                    continue
                candidates.append(
                    NameMatch(
                        curie=curie,
                        label=label,
                        matched_text=" ".join(tokens[start:end]),
                        start=start,
                        end=end,
                        token_count=len(name_tokens),
                    )
                )
        # Prefer the longest match at each start, then drop overlaps.
        selected: list[NameMatch] = []
        last_end = -1
        for match in sorted(candidates, key=lambda item: (item.start, -item.token_count)):
            if match.start >= last_end:
                selected.append(match)
                last_end = match.end
        return selected


# ------------------------------------------------------------------ xrefs
@dataclass(frozen=True)
class ConditionMatch:
    curie: str
    label: str
    method: str
    matched_text: str


class ConditionMapper:
    """Resolve free text to MONDO CURIEs using names and inverted xrefs."""

    def __init__(
        self,
        *,
        name_index: DiseaseNameIndex,
        xrefs: Mapping[str, str] | None = None,
        ambiguous_xrefs: int = 0,
        registry_entries: int = 0,
        registry_without_curie: int = 0,
    ) -> None:
        self._name_index = name_index
        self._xrefs = dict(xrefs or {})
        self.ambiguous_xrefs = ambiguous_xrefs
        self.registry_entries = registry_entries
        self.registry_without_curie = registry_without_curie

    @classmethod
    def from_paths(
        cls,
        registry_path: Path,
        db_path: Path | None = None,
    ) -> ConditionMapper:
        entries, without_curie = load_registry_entries(registry_path)
        xrefs: dict[str, str] = {}
        ambiguous = 0
        if db_path is not None and db_path.is_file():
            xrefs, ambiguous = load_mondo_xrefs(db_path)
        return cls(
            name_index=DiseaseNameIndex(entries),
            xrefs=xrefs,
            ambiguous_xrefs=ambiguous,
            registry_entries=len(entries) + without_curie,
            registry_without_curie=without_curie,
        )

    @property
    def xref_count(self) -> int:
        return len(self._xrefs)

    @property
    def name_count(self) -> int:
        return self._name_index.size

    @property
    def ambiguous_names(self) -> int:
        return self._name_index.ambiguous_names

    def map_text(self, text: str) -> list[ConditionMatch]:
        if not text:
            return []
        matches: list[ConditionMatch] = []
        seen: set[str] = set()
        for xref_match in _XREF_IN_TEXT.finditer(text):
            key = f"{xref_match.group(1).upper()}:{xref_match.group(2).upper()}"
            curie = self._xrefs.get(key)
            if curie is None or curie in seen:
                continue
            seen.add(curie)
            matches.append(
                ConditionMatch(
                    curie=curie,
                    label=self._name_index.labels_by_curie.get(curie, ""),
                    method="xref",
                    matched_text=xref_match.group(0),
                )
            )
        for name_match in self._name_index.find(text):
            if name_match.curie in seen:
                continue
            seen.add(name_match.curie)
            matches.append(
                ConditionMatch(
                    curie=name_match.curie,
                    label=name_match.label,
                    method="name",
                    matched_text=name_match.matched_text,
                )
            )
        return matches


def load_registry_entries(registry_path: Path) -> tuple[list[tuple[str, str]], int]:
    """Return ``(name, mondo_curie)`` pairs and the count lacking a CURIE.

    ``mondo_id`` is authoritative. Some registry rows only carry a MONDO
    identifier in ``efo_id`` (``MONDO_0007915``); that identifier is reused as
    ``MONDO:0007915`` rather than dropped. No other namespace is reinterpreted.
    """
    payload = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    diseases = payload.get("diseases", []) if isinstance(payload, dict) else payload
    entries: list[tuple[str, str]] = []
    without_curie = 0
    for item in diseases:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        curie = str(item.get("mondo_id") or "").strip()
        if not curie:
            efo_id = str(item.get("efo_id") or "").strip()
            match = re.fullmatch(r"MONDO[_:](\d+)", efo_id, re.IGNORECASE)
            if match:
                curie = f"MONDO:{match.group(1)}"
        if not name:
            continue
        if not curie:
            without_curie += 1
            continue
        entries.append((name, curie))
    return entries, without_curie


def load_mondo_xrefs(
    db_path: Path,
    prefixes: Sequence[str] = XREF_PREFIXES,
) -> tuple[dict[str, str], int]:
    """Invert MONDO xrefs (UMLS/MedGen/OMIM) to ``xref -> MONDO``.

    Ambiguous xrefs (one identifier pointing at several MONDO terms) are
    dropped and counted rather than guessed.
    """
    prefix_set = {prefix.upper() for prefix in prefixes}
    path = Path(db_path)
    if not path.is_file():
        return {}, 0
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT subject_curie, object_curie FROM entity_mappings "
            "WHERE subject_curie LIKE 'MONDO:%'"
        )
        grouped: dict[str, set[str]] = defaultdict(set)
        for subject, obj in rows:
            prefix, separator, local = str(obj).partition(":")
            if not separator or prefix.upper() not in prefix_set:
                continue
            grouped[f"{prefix.upper()}:{local.upper()}"].add(str(subject))
    finally:
        connection.close()
    xrefs: dict[str, str] = {}
    ambiguous = 0
    for key, subjects in grouped.items():
        if len(subjects) == 1:
            xrefs[key] = next(iter(subjects))
        else:
            ambiguous += 1
    return xrefs, ambiguous


# ------------------------------------------------------------- record mapping
@dataclass
class MappingStats:
    fetched: int = 0
    emitted: int = 0
    mapped_by_name: int = 0
    mapped_by_xref: int = 0
    skipped_unmapped: int = 0
    skipped_missing_drug: int = 0
    skipped_duplicate: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "fetched": self.fetched,
            "emitted": self.emitted,
            "mapped_by_name": self.mapped_by_name,
            "mapped_by_xref": self.mapped_by_xref,
            "skipped_unmapped": self.skipped_unmapped,
            "skipped_missing_drug": self.skipped_missing_drug,
            "skipped_duplicate": self.skipped_duplicate,
        }


@dataclass
class MappingResult:
    records: list[dict[str, Any]] = field(default_factory=list)
    stats: MappingStats = field(default_factory=MappingStats)


def map_label_records(
    records: Iterable[Mapping[str, Any]],
    mapper: ConditionMapper,
) -> MappingResult:
    """Map normalized ``drug/label`` records to adapter records."""
    result = MappingResult()
    seen: set[tuple[str, str, str]] = set()
    for record in records:
        result.stats.fetched += 1
        drug_name = str(record.get("drug_name") or "").strip()
        if not drug_name:
            result.stats.skipped_missing_drug += 1
            continue
        matches = mapper.map_text(str(record.get("indication_text") or ""))
        if not matches:
            result.stats.skipped_unmapped += 1
            continue
        primary = matches[0]
        report_id = str(record.get("report_id") or "")
        dedupe_key = (report_id or f"{drug_name}|{primary.curie}", primary.curie, "indication")
        if dedupe_key in seen:
            result.stats.skipped_duplicate += 1
            continue
        seen.add(dedupe_key)
        result.records.append(
            {
                "drug_name": drug_name,
                "pubchem_cid": record.get("pubchem_cid"),
                "condition_curie": primary.curie,
                "condition_name": primary.label or primary.matched_text,
                "report_id": report_id,
                "record_type": "indication",
                "mapping_method": primary.method,
                "matched_text": primary.matched_text,
            }
        )
        result.stats.emitted += 1
        if primary.method == "xref":
            result.stats.mapped_by_xref += 1
        else:
            result.stats.mapped_by_name += 1
    return result


def map_event_records(
    records: Iterable[Mapping[str, Any]],
    mapper: ConditionMapper,
) -> MappingResult:
    """Map normalized ``drug/event`` reactions to adapter records."""
    result = MappingResult()
    seen: set[tuple[str, str, str]] = set()
    for record in records:
        result.stats.fetched += 1
        drug_name = str(record.get("drug_name") or "").strip()
        if not drug_name:
            result.stats.skipped_missing_drug += 1
            continue
        reactions = [str(item) for item in record.get("reactions") or [] if str(item).strip()]
        mapped_for_record = False
        for reaction in reactions:
            matches = mapper.map_text(reaction)
            if not matches:
                continue
            primary = matches[0]
            report_id = str(record.get("report_id") or "")
            dedupe_key = (
                report_id or f"{drug_name}|{primary.curie}",
                primary.curie,
                "adverse_event",
            )
            if dedupe_key in seen:
                result.stats.skipped_duplicate += 1
                continue
            seen.add(dedupe_key)
            result.records.append(
                {
                    "drug_name": drug_name,
                    "pubchem_cid": record.get("pubchem_cid"),
                    "condition_curie": primary.curie,
                    "condition_name": primary.label or reaction,
                    "report_id": report_id,
                    "record_type": "adverse_event",
                    "mapping_method": primary.method,
                    "matched_text": primary.matched_text,
                }
            )
            result.stats.emitted += 1
            mapped_for_record = True
            if primary.method == "xref":
                result.stats.mapped_by_xref += 1
            else:
                result.stats.mapped_by_name += 1
        if not mapped_for_record:
            result.stats.skipped_unmapped += 1
    return result


# ------------------------------------------------------------------ fetching
def fetch_records(
    client: OpenFDAClient,
    *,
    endpoint: str,
    search: str | None,
    limit: int,
    page_size: int,
) -> list[dict[str, Any]]:
    """Fetch up to ``limit`` raw records, paging through the OpenFDA API."""
    if limit < 0:
        raise ValueError("limit must be >= 0")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")
    collected: list[dict[str, Any]] = []
    skip = 0
    while len(collected) < limit:
        page_limit = min(page_size, limit - len(collected))
        try:
            page = client.search(endpoint, search=search, limit=page_limit, skip=skip)
        except OpenFDANotFoundError:
            break
        if not page:
            break
        collected.extend(page)
        skip += len(page)
        if len(page) < page_limit:
            break
        if skip >= MAX_SKIP:
            if len(collected) < limit:
                raise OpenFDAError(
                    "OpenFDA pagination stops at skip "
                    f"{MAX_SKIP}; narrow --search or lower --limit before fetching more"
                )
            break
    return collected[:limit]


# ---------------------------------------------------------------- validation
def validate_records(
    records: Sequence[Mapping[str, Any]],
    *,
    version: str = "2026.1",
) -> dict[str, Any]:
    """Import records with the OpenFDA adapter into a TEMPORARY SQLite store."""
    from med_research.biomed.imports.openfda_adapter import OpenFDAImportAdapter
    from med_research.biomed.imports.service import ImportService
    from med_research.biomed.models import ResourcePolicy
    from med_research.biomed.repository import BiomedicalRepository

    policy = ResourcePolicy(
        resource_name="openfda",
        license_id="Public Domain",
        license_url="https://open.fda.gov/",
        redistribution_policy="user_supplied",
    )
    with tempfile.TemporaryDirectory(prefix="nosograph-openfda-validate-") as tmp:
        root = Path(tmp)
        artifact = root / "openfda_records.json"
        artifact.write_text(
            json.dumps({"results": list(records)}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        bundle = OpenFDAImportAdapter().parse(artifact, policy, version=version)
        repository = BiomedicalRepository(root / "biomedical.sqlite3")
        repository.initialize()
        report = ImportService(repository).import_bundle(bundle)
        result = {
            "snapshot_id": str(report.snapshot_id),
            "counts": report.counts.model_dump(),
            "warnings": len(report.warnings),
        }
        # Windows keeps SQLite handles locked until the connection objects are
        # collected, so release them before the temporary directory is removed.
        del repository
        gc.collect()
        return result


# ---------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch OpenFDA drug records and map conditions to MONDO CURIEs."
    )
    parser.add_argument(
        "--endpoint",
        choices=("label", "event"),
        default="label",
        help="OpenFDA endpoint to query (default: label)",
    )
    parser.add_argument(
        "--search",
        default=None,
        help="OpenFDA search expression (defaults to records carrying the mapped field)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Maximum raw records to fetch (default: {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=DEFAULT_PAGE_SIZE,
        help=f"OpenFDA page size, at most {MAX_PAGE_SIZE} (default: {DEFAULT_PAGE_SIZE})",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Response cache directory (default: {DEFAULT_CACHE_DIR})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Adapter JSON output path (default: <cache-dir>/<endpoint>_records.json)",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_PATH,
        help=f"Disease registry JSON (default: {DEFAULT_REGISTRY_PATH})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Biomedical SQLite store with MONDO mappings (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use only cached OpenFDA responses (never touch the network)",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Import the emitted bundle into a temporary SQLite store and report counts",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS:g})",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help=f"Retries for rate limits/server errors (default: {DEFAULT_MAX_RETRIES})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    endpoint = DRUG_LABEL_ENDPOINT if args.endpoint == "label" else DRUG_EVENT_ENDPOINT
    search = args.search or DEFAULT_SEARCH[args.endpoint]

    if not args.registry.is_file():
        print(f"error: disease registry not found at {args.registry}", file=sys.stderr)
        return 2
    mapper = ConditionMapper.from_paths(args.registry, args.db)
    if not args.db.is_file():
        print(
            f"warning: {args.db} not found; mapping by disease name only (no inverted MONDO xrefs)",
            file=sys.stderr,
        )

    client = OpenFDAClient(
        cache_dir=args.cache_dir,
        timeout=args.timeout,
        max_retries=args.max_retries,
        offline=args.offline,
    )
    try:
        raw_records = fetch_records(
            client,
            endpoint=endpoint,
            search=search,
            limit=args.limit,
            page_size=args.page_size,
        )
    except OpenFDAError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.endpoint == "label":
        mapping = map_label_records(
            (parse_label_record(record) for record in raw_records),
            mapper,
        )
    else:
        mapping = map_event_records(
            (parse_event_record(record) for record in raw_records),
            mapper,
        )

    output_path = args.output or (args.cache_dir / f"{args.endpoint}_records.json")
    payload = {
        "metadata": {
            "source": "openfda",
            "endpoint": args.endpoint,
            "search": search,
            "limit": args.limit,
            "mapping": mapping.stats.to_dict(),
            "registry_entries": mapper.registry_entries,
            "registry_without_curie": mapper.registry_without_curie,
            "ambiguous_registry_names": mapper.ambiguous_names,
            "xref_keys": mapper.xref_count,
            "ambiguous_xrefs": mapper.ambiguous_xrefs,
        },
        "results": mapping.records,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    stats = mapping.stats
    print(
        f"OpenFDA {args.endpoint}: fetched {stats.fetched}, emitted {stats.emitted} "
        f"(name {stats.mapped_by_name}, xref {stats.mapped_by_xref}), "
        f"unmapped {stats.skipped_unmapped}, missing drug {stats.skipped_missing_drug}, "
        f"duplicates {stats.skipped_duplicate}"
    )
    if mapper.registry_without_curie:
        print(
            f"  registry entries without MONDO CURIE skipped: {mapper.registry_without_curie}",
            file=sys.stderr,
        )
    if mapper.ambiguous_names:
        print(
            f"  ambiguous registry names skipped: {mapper.ambiguous_names}",
            file=sys.stderr,
        )
    if mapper.ambiguous_xrefs:
        print(f"  ambiguous MONDO xrefs skipped: {mapper.ambiguous_xrefs}", file=sys.stderr)
    print(f"wrote {output_path}")

    if args.validate:
        validation = validate_records(mapping.records)
        counts = validation["counts"]
        print(
            "validated in temporary store: "
            f"{counts['entities']} entities, {counts['claims']} claims, "
            f"{counts['evidence']} evidence, {validation['warnings']} warnings"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
