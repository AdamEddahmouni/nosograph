"""Fetch ChEMBL IC50 bioactivities for CI-validated disease gene targets.

The script reads the gene list of every disease module listed in
``med_research.diseases.identifiers.CI_VALIDATED_DISEASES``, resolves each gene
to a ChEMBL target through :class:`ChEMBLClient`, and fetches a bounded number
of IC50 activities per target.

Responses are cached as JSON under ``src/data/chembl/`` (gitignored) and the
final artifact is adapter-ready JSON for ``ChEMBLImportAdapter``.  The bundle is
validated against a throw-away SQLite store, never the canonical
``data/biomedical.sqlite3``.

Usage:
    python scripts/fetch_chembl_bioactivities.py
    python scripts/fetch_chembl_bioactivities.py --limit 5
    python scripts/fetch_chembl_bioactivities.py --offline
    python scripts/fetch_chembl_bioactivities.py --skip-validate
"""

from __future__ import annotations

import argparse
import gc
import json
import logging
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

ROOT = Path(__file__).resolve().parents[1]
DISEASES_ROOT = ROOT / "src" / "med_research" / "diseases"
DEFAULT_CACHE_DIR = ROOT / "src" / "data" / "chembl"
DEFAULT_LIMIT = 10
DEFAULT_RATE_LIMIT = 0.5
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = 0.5
ACTIVITY_TYPE = "IC50"

T = TypeVar("T")


class BioactivityClient(Protocol):
    """Subset of :class:`ChEMBLClient` used by this script (fakeable in tests)."""

    def search_target(self, query_term: str) -> dict[str, Any] | None: ...

    def get_target_bioactivities(
        self, target_chembl_id: str, activity_type: str = ACTIVITY_TYPE, limit: int = 15
    ) -> list[dict[str, Any]]: ...


@dataclass
class FetchStats:
    """Counters reported at the end of a fetch run."""

    genes: int = 0
    targets_resolved: int = 0
    target_lookups_failed: int = 0
    activities: int = 0
    adapter_records: int = 0


# Gene loading ---------------------------------------------------------------


def disease_genes_path(disease_id: str, diseases_root: Path | None = None) -> Path:
    root = Path(diseases_root) if diseases_root is not None else DISEASES_ROOT
    return root / disease_id / "data" / "genes.json"


def load_disease_gene_symbols(disease_id: str, diseases_root: Path | None = None) -> list[str]:
    """Return the gene symbols declared by one disease module."""
    path = disease_genes_path(disease_id, diseases_root)
    if not path.is_file():
        raise FileNotFoundError(f"genes.json not found for disease module {disease_id!r}: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("genes", []) if isinstance(payload, dict) else payload
    symbols: list[str] = []
    for entry in entries or []:
        if isinstance(entry, dict):
            symbol = str(entry.get("id") or entry.get("symbol") or "").strip()
        else:
            symbol = str(entry).strip()
        if symbol:
            symbols.append(symbol)
    return symbols


def collect_gene_symbols(
    disease_ids: Iterable[str] | None = None,
    diseases_root: Path | None = None,
) -> list[str]:
    """Union the gene symbols of several disease modules (case-insensitive dedupe)."""
    if disease_ids is None:
        from med_research.diseases.identifiers import CI_VALIDATED_DISEASES

        disease_ids = CI_VALIDATED_DISEASES
    unique: dict[str, str] = {}
    for disease_id in sorted(disease_ids):
        for symbol in load_disease_gene_symbols(disease_id, diseases_root):
            unique.setdefault(symbol.upper(), symbol)
    return sorted(unique.values(), key=str.upper)


# Cache helpers --------------------------------------------------------------


def _safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_") or "item"


def target_cache_path(cache_dir: Path, gene: str) -> Path:
    return Path(cache_dir) / "targets" / f"{_safe_filename(gene)}.json"


def activity_cache_path(
    cache_dir: Path, target_chembl_id: str, limit: int, activity_type: str = ACTIVITY_TYPE
) -> Path:
    name = f"{_safe_filename(target_chembl_id)}_{activity_type}_limit{limit}.json"
    return Path(cache_dir) / "activities" / name


def read_json(path: Path) -> Any | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _cached_target(cache_dir: Path, gene: str) -> dict[str, Any] | None:
    payload = read_json(target_cache_path(cache_dir, gene))
    if isinstance(payload, dict):
        target = payload.get("target")
        if isinstance(target, dict) and target.get("target_chembl_id"):
            return target
    return None


def _cached_activities(
    cache_dir: Path, target_chembl_id: str, limit: int
) -> list[dict[str, Any]] | None:
    payload = read_json(activity_cache_path(cache_dir, target_chembl_id, limit))
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return None


# Fetching -------------------------------------------------------------------


def _rate_limit(rate_limit: float, sleep: Callable[[float], None]) -> None:
    if rate_limit > 0:
        sleep(rate_limit)


def call_with_retries(
    call: Callable[[], T],
    *,
    retries: int,
    backoff: float,
    sleep: Callable[[float], None],
    retry_when: Callable[[T], bool] | None = None,
) -> T:
    """Call ``call`` up to ``retries`` times, sleeping between attempts."""
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            result = call()
        except Exception:
            if attempt == attempts - 1:
                raise
        else:
            if retry_when is None or not retry_when(result) or attempt == attempts - 1:
                return result
        sleep(backoff * (2**attempt))
    raise RuntimeError("retry loop exhausted")  # pragma: no cover - defensive


def resolve_target(
    client: BioactivityClient,
    gene: str,
    *,
    cache_dir: Path,
    refresh: bool = False,
    offline: bool = False,
    rate_limit: float = DEFAULT_RATE_LIMIT,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any] | None:
    """Resolve a gene symbol to a ChEMBL target, using the on-disk cache."""
    if not refresh:
        cached = _cached_target(cache_dir, gene)
        if cached is not None:
            return cached
    if offline:
        return None
    _rate_limit(rate_limit, sleep)
    target = call_with_retries(
        lambda: client.search_target(gene),
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        retry_when=lambda result: result is None,
    )
    if target and target.get("target_chembl_id"):
        write_json(target_cache_path(cache_dir, gene), {"gene": gene, "target": target})
        return target
    return None


def fetch_activities(
    client: BioactivityClient,
    target_chembl_id: str,
    *,
    limit: int,
    cache_dir: Path,
    refresh: bool = False,
    offline: bool = False,
    rate_limit: float = DEFAULT_RATE_LIMIT,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Fetch bounded IC50 activities for one target, using the on-disk cache.

    Empty responses are not cached so a transient ChEMBL outage is retried on
    the next run instead of being frozen into the cache.
    """
    if not refresh:
        cached = _cached_activities(cache_dir, target_chembl_id, limit)
        if cached is not None:
            return cached
    if offline:
        return []
    _rate_limit(rate_limit, sleep)
    activities = call_with_retries(
        lambda: client.get_target_bioactivities(
            target_chembl_id, activity_type=ACTIVITY_TYPE, limit=limit
        ),
        retries=retries,
        backoff=backoff,
        sleep=sleep,
    )
    normalized = [item for item in activities or [] if isinstance(item, dict)]
    if normalized:
        write_json(activity_cache_path(cache_dir, target_chembl_id, limit), normalized)
    return normalized


# Conversion -----------------------------------------------------------------


def _coerce_value(raw: Any) -> Any:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return raw


def to_adapter_records(
    activities: Iterable[dict[str, Any]],
    *,
    target_chembl_id: str,
    target_name: str,
) -> list[dict[str, Any]]:
    """Convert ``ChEMBLClient`` activity dicts to ``ChEMBLImportAdapter`` JSON."""
    records: list[dict[str, Any]] = []
    for index, activity in enumerate(activities):
        molecule_id = activity.get("molecule_chembl_id")
        value = _coerce_value(activity.get("value"))
        if not molecule_id or value is None:
            continue
        activity_id = activity.get("activity_id")
        if activity_id in (None, ""):
            activity_id = f"{target_chembl_id}:{molecule_id}:{index}"
        records.append(
            {
                "activity_id": str(activity_id),
                "molecule_chembl_id": str(molecule_id),
                "molecule_name": activity.get("molecule_pref_name") or str(molecule_id),
                "target_chembl_id": activity.get("target_chembl_id") or target_chembl_id,
                "target_name": target_name or target_chembl_id,
                "standard_type": activity.get("activity_type") or ACTIVITY_TYPE,
                "value": value,
            }
        )
    return records


def fetch_bioactivities(
    *,
    client: BioactivityClient,
    genes: Iterable[str],
    limit: int,
    cache_dir: Path,
    refresh: bool = False,
    offline: bool = False,
    rate_limit: float = DEFAULT_RATE_LIMIT,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], FetchStats]:
    """Resolve every gene and collect adapter records for its IC50 activities."""
    gene_list = list(genes)
    stats = FetchStats(genes=len(gene_list))
    records: list[dict[str, Any]] = []
    for gene in gene_list:
        target = resolve_target(
            client,
            gene,
            cache_dir=cache_dir,
            refresh=refresh,
            offline=offline,
            rate_limit=rate_limit,
            retries=retries,
            backoff=backoff,
            sleep=sleep,
        )
        if target is None:
            stats.target_lookups_failed += 1
            continue
        stats.targets_resolved += 1
        target_id = str(target["target_chembl_id"])
        target_name = str(target.get("pref_name") or gene)
        activities = fetch_activities(
            client,
            target_id,
            limit=limit,
            cache_dir=cache_dir,
            refresh=refresh,
            offline=offline,
            rate_limit=rate_limit,
            retries=retries,
            backoff=backoff,
            sleep=sleep,
        )
        stats.activities += len(activities)
        records.extend(
            to_adapter_records(activities, target_chembl_id=target_id, target_name=target_name)
        )
    stats.adapter_records = len(records)
    return records, stats


# Validation -----------------------------------------------------------------


def validate_bundle(artifact_path: Path, *, version: str = "unknown") -> Any:
    """Import a ChEMBL adapter bundle into a temporary SQLite store.

    The canonical ``data/biomedical.sqlite3`` store is never touched.
    """
    from med_research.biomed.imports.chembl_adapter import ChEMBLImportAdapter
    from med_research.biomed.imports.service import ImportService
    from med_research.biomed.models import ResourcePolicy
    from med_research.biomed.repository import BiomedicalRepository

    policy = ResourcePolicy(resource_name="chembl", redistribution_policy="permitted")
    bundle = ChEMBLImportAdapter().parse(Path(artifact_path), policy, version=version)
    with tempfile.TemporaryDirectory(prefix="chembl-import-validation-") as tmp_dir:
        repository = BiomedicalRepository(Path(tmp_dir) / "chembl-validation.sqlite3")
        repository.initialize()
        report = ImportService(repository).import_bundle(bundle, activate=True)
        # Windows keeps the SQLite handle until the repository is collected.
        del repository
        gc.collect()
        return report


# CLI ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fetch ChEMBL IC50 bioactivities for the genes of the 8 CI-validated "
            "disease modules and validate the ChEMBL import bundle."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Maximum IC50 activities per target (default: {DEFAULT_LIMIT}).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Response cache directory (default: {DEFAULT_CACHE_DIR}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Adapter JSON output path (default: <cache-dir>/chembl_bioactivities.json).",
    )
    parser.add_argument(
        "--rate-limit",
        type=float,
        default=DEFAULT_RATE_LIMIT,
        help=f"Seconds to sleep between API calls, 0 disables (default: {DEFAULT_RATE_LIMIT}).",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help=f"Attempts per API call (default: {DEFAULT_RETRIES}).",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore cached responses and refetch them.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use cached responses only; never call ChEMBL.",
    )
    parser.add_argument(
        "--skip-validate",
        action="store_true",
        help="Do not import the bundle into a temporary SQLite store.",
    )
    parser.add_argument(
        "--version",
        default="unknown",
        help="ChEMBL release version recorded on the import snapshot (default: unknown).",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client: BioactivityClient | None = None,
) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.retries < 1:
        parser.error("--retries must be >= 1")
    if args.rate_limit < 0:
        parser.error("--rate-limit must be >= 0")

    output_path: Path = args.output or Path(args.cache_dir) / "chembl_bioactivities.json"
    genes = collect_gene_symbols()
    print(f"Loaded CI-validated disease modules: {len(genes)} unique genes")

    if client is None:
        from med_research.pipeline.external.chembl_uniprot import ChEMBLClient

        client = ChEMBLClient()

    records, stats = fetch_bioactivities(
        client=client,
        genes=genes,
        limit=args.limit,
        cache_dir=Path(args.cache_dir),
        refresh=args.refresh,
        offline=args.offline,
        rate_limit=args.rate_limit,
        retries=args.retries,
    )

    print(
        f"Targets resolved: {stats.targets_resolved}/{stats.genes} "
        f"({stats.target_lookups_failed} unresolved)"
    )
    print(f"Activities fetched: {stats.activities}")
    print(f"Adapter records: {stats.adapter_records}")

    if not records:
        if args.offline:
            print(
                "Offline mode: no cached ChEMBL activities are available under "
                f"{args.cache_dir}. Run online first.",
                file=sys.stderr,
            )
        else:
            print(
                "ChEMBL API unreachable: no gene target could be resolved "
                "(all target lookups failed).",
                file=sys.stderr,
            )
        return 1

    write_json(output_path, records)
    print(f"Wrote {output_path}")

    if not args.skip_validate:
        report = validate_bundle(output_path, version=args.version)
        counts = report.counts
        print(
            "Validation (temporary SQLite): "
            f"entities={counts.entities} revisions={counts.entity_revisions} "
            f"claims={counts.claims} evidence={counts.evidence}"
        )
        print("Temporary validation store removed; data/biomedical.sqlite3 untouched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
