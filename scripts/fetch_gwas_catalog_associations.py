#!/usr/bin/env python
"""Fetch and filter GWAS Catalog associations for the disease registry.

Downloads the ontology-annotated association export from the EBI GWAS FTP
release, streams the TSV out of the zip, keeps rows whose ``MAPPED_TRAIT_URI``
names a disease identifier already in the registry, and writes a bounded TSV
that ``GwasCatalogImportAdapter`` consumes directly.

Usage::

    python scripts/fetch_gwas_catalog_associations.py --limit 20000 --validate
    python scripts/fetch_gwas_catalog_associations.py --offline
"""

from __future__ import annotations

import argparse
import csv
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

import requests

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "src" / "med_research" / "diseases" / "disease_registry.json"
CACHE_DIR = ROOT / "src" / "data" / "gwas"
DEFAULT_ZIP_URL = (
    "https://ftp.ebi.ac.uk/pub/databases/gwas/releases/2026/12/08/"
    "gwas-catalog-associations_ontology-annotated-full.zip"
)
DEFAULT_ARCHIVE_NAME = "gwas-catalog-associations_ontology-annotated-full.zip"
TRAIT_COLUMN = "MAPPED_TRAIT_URI"
DEFAULT_LIMIT = 20000


def registry_trait_ids(path: Path = REGISTRY_PATH) -> set[str]:
    """Registry EFO/MONDO identifiers in ``PREFIX:ID`` form."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    ids: set[str] = set()
    for entry in payload.get("diseases", []):
        for field in ("efo_id", "mondo_id"):
            value = str(entry.get(field) or "").strip().upper()
            if value:
                ids.add(value.replace("_", ":"))
    return ids


def curie_from_uri(value: object) -> str:
    """Extract ``PREFIX:ID`` from an ontology URL or a bare id."""
    text = str(value or "").strip()
    if not text:
        return ""
    tail = text.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    return tail.replace("_", ":").upper()


def trait_curies(field: object) -> list[str]:
    """All CURIEs in a (possibly comma-separated) mapped-trait field."""
    return [
        curie for curie in (curie_from_uri(part) for part in str(field or "").split(",")) if curie
    ]


def filter_association_stream(
    handle: TextIO,
    allowed: set[str],
    *,
    limit: int = DEFAULT_LIMIT,
) -> tuple[list[str], list[list[str]], dict[str, int]]:
    """Keep rows whose trait URI intersects ``allowed``, up to ``limit``."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    reader = csv.reader(handle, delimiter="\t")
    header = next(reader)
    try:
        index = header.index(TRAIT_COLUMN)
    except ValueError as exc:
        raise ValueError(f"GWAS associations are missing the {TRAIT_COLUMN} column") from exc
    kept: list[list[str]] = []
    scanned = 0
    for row in reader:
        scanned += 1
        if len(row) <= index:
            continue
        if not set(trait_curies(row[index])) & allowed:
            continue
        kept.append(row)
        if len(kept) >= limit:
            break
    return header, kept, {"scanned": scanned, "kept": len(kept)}


def _iter_zst_tsv(archive_path: Path) -> Iterator[TextIO]:
    archive = zipfile.ZipFile(archive_path)
    try:
        member = archive.namelist()[0]
        with archive.open(member) as raw:
            import io

            yield io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
    finally:
        archive.close()


def download_archive(url: str, destination: Path) -> Path:
    """Stream the release zip to ``destination`` atomically."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    with requests.get(url, stream=True, timeout=600) as response:
        response.raise_for_status()
        with partial.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1 << 20):
                handle.write(chunk)
    partial.replace(destination)
    return destination


def write_filtered_tsv(
    source_archive: Path,
    output: Path,
    allowed: set[str],
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, int]:
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_suffix(output.suffix + ".part")
    with partial.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        stats: dict[str, int] = {}
        for handle in _iter_zst_tsv(source_archive):
            header, rows, stats = filter_association_stream(handle, allowed, limit=limit)
            writer.writerow(header)
            writer.writerows(rows)
    partial.replace(output)
    return stats


def validate_artifact(path: Path) -> Any:
    """Import the filtered TSV into a temporary store with the GWAS adapter."""
    import tempfile

    from med_research.biomed.imports.gwas_catalog_adapter import GwasCatalogImportAdapter
    from med_research.biomed.imports.service import ImportService
    from med_research.biomed.models import ResourcePolicy
    from med_research.biomed.repository import BiomedicalRepository

    policy = ResourcePolicy(
        resource_name="gwas_catalog",
        license_id="EMBL-EBI-ToU",
        license_url="https://www.ebi.ac.uk/about/terms-of-use",
        redistribution_policy="user_supplied",
    )
    bundle = GwasCatalogImportAdapter().parse(path, policy, version="filtered")
    with tempfile.TemporaryDirectory(prefix="gwas-import-validation-") as tmp:
        repository = BiomedicalRepository(Path(tmp) / "gwas-validation.sqlite3")
        repository.initialize()
        report = ImportService(repository).import_bundle(bundle, activate=True)
        import gc

        del repository
        gc.collect()
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_ZIP_URL)
    parser.add_argument("--archive", type=Path, default=CACHE_DIR / DEFAULT_ARCHIVE_NAME)
    parser.add_argument("--output", type=Path, default=CACHE_DIR / "gwas_associations_filtered.tsv")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--offline", action="store_true", help="Use the cached archive only")
    parser.add_argument("--validate", action="store_true", help="Import into a temporary store")
    args = parser.parse_args(argv)

    if not args.archive.is_file():
        if args.offline:
            parser.error(f"--offline requested but no cached archive at {args.archive}")
        print(f"Downloading {args.url}")
        download_archive(args.url, args.archive)

    allowed = registry_trait_ids(args.registry)
    print(f"Registry trait identifiers: {len(allowed)}")
    stats = write_filtered_tsv(args.archive, args.output, allowed, limit=args.limit)
    print(f"Scanned rows: {stats['scanned']}; kept: {stats['kept']} -> {args.output}")

    if args.validate:
        report = validate_artifact(args.output)
        counts = report.counts
        print(
            "Validation (temporary SQLite): "
            f"entities={counts.entities} claims={counts.claims} evidence={counts.evidence}"
        )
    return 0 if stats["kept"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
