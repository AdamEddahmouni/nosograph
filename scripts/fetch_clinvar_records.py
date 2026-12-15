"""Convert NCBI ClinVar variant summary data into adapter JSON records.

Streams ``variant_summary.txt.gz`` from the NCBI FTP mirror, keeps pathogenic
variant rows that carry a MONDO phenotype id, deduplicates by
``(gene_symbol, condition_curie)`` and writes adapter records consumed by
``ClinVarImportAdapter``.

Usage:
    python scripts/fetch_clinvar_records.py
    python scripts/fetch_clinvar_records.py --offline --limit 500
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TextIO

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = "https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/variant_summary.txt.gz"
CACHE_PATH = ROOT / "src" / "data" / "clinvar" / "variant_summary.txt.gz"
OUTPUT_PATH = ROOT / "src" / "data" / "clinvar" / "clinvar_records.json"

KEPT_SIGNIFICANCE = frozenset(
    {
        "Pathogenic",
        "Likely pathogenic",
        "Pathogenic/Likely pathogenic",
    }
)
MONDO_ID = re.compile(r"MONDO:\d+")

# Columns needed from variant_summary.txt. AlleleID/VariationID are optional so
# older header layouts still convert (the adapter hashes a record id fallback).
REQUIRED_COLUMNS = (
    "GeneSymbol",
    "GeneID",
    "ClinicalSignificance",
    "PhenotypeIDS",
    "PhenotypeList",
)
OPTIONAL_COLUMNS = ("VariationID", "AlleleID")

_MISSING_VALUES = frozenset({"", "-", "na", "n/a", "none", "not provided"})


def _clean(value: str | None) -> str:
    text = (value or "").strip()
    return "" if text.casefold() in _MISSING_VALUES else text


def _mondo_ids(phenotype_ids: str) -> list[str]:
    """Return unique MONDO ids in first-seen order (any list separator)."""
    return list(dict.fromkeys(MONDO_ID.findall(phenotype_ids or "")))


def _vcv_id(row: dict[str, str]) -> str:
    variation_id = _clean(row.get("VariationID"))
    if variation_id.isdigit():
        return f"VCV{int(variation_id):09d}"
    allele_id = _clean(row.get("AlleleID"))
    if allele_id:
        return f"ClinVar:Allele{allele_id}"
    return ""


def iter_variant_rows(handle: TextIO) -> Iterator[dict[str, str]]:
    """Yield only the variant_summary columns the converter needs."""
    reader = csv.reader(handle, delimiter="\t")
    try:
        header = next(reader)
    except StopIteration:
        return
    header = [name.strip().lstrip("#") for name in header]
    indexes = {
        name: header.index(name)
        for name in (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS)
        if name in header
    }
    missing = [name for name in REQUIRED_COLUMNS if name not in indexes]
    if missing:
        raise ValueError(f"variant_summary header is missing columns: {', '.join(missing)}")
    for values in reader:
        if not values:
            continue
        yield {
            name: values[index] if index < len(values) else "" for name, index in indexes.items()
        }


def convert_rows(
    rows: Iterable[dict[str, str]],
    *,
    limit: int = 5000,
) -> list[dict[str, str]]:
    """Convert variant_summary rows into adapter records, deduplicated and capped."""
    records: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        significance = _clean(row.get("ClinicalSignificance"))
        if significance not in KEPT_SIGNIFICANCE:
            continue
        condition_ids = _mondo_ids(row.get("PhenotypeIDS", ""))
        if not condition_ids:
            continue
        gene_symbol = _clean(row.get("GeneSymbol"))
        if not gene_symbol:
            continue
        condition_curie = condition_ids[0]
        key = (gene_symbol, condition_curie)
        if key in seen:
            continue
        seen.add(key)
        names = [name for name in row.get("PhenotypeList", "").split("|") if _clean(name)]
        condition_name = names[0] if len(names) == 1 else condition_curie
        records.append(
            {
                "vcv_id": _vcv_id(row),
                "gene_symbol": gene_symbol,
                "gene_id": _clean(row.get("GeneID")),
                "condition_curie": condition_curie,
                "condition_name": condition_name,
                "clinical_significance": significance,
            }
        )
        if len(records) >= limit:
            break
    return records


def _is_gzip(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(2) == b"\x1f\x8b"


def download_variant_summary(url: str, destination: Path, *, timeout: float = 120.0) -> Path:
    """Stream the variant summary archive to disk atomically."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    try:
        with requests.get(url, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            written = 0
            next_report = 50 * 1024 * 1024
            with partial.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)
                    if written >= next_report:
                        next_report += 50 * 1024 * 1024
                        if total:
                            print(f"  {written / 1e6:.0f}/{total / 1e6:.0f} MB", flush=True)
                        else:
                            print(f"  {written / 1e6:.0f} MB", flush=True)
            if total and written != total:
                raise RuntimeError(f"incomplete download: {written} of {total} bytes")
        if not _is_gzip(partial):
            raise RuntimeError("downloaded file is not gzip-compressed")
        partial.replace(destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return destination


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert ClinVar variant_summary.txt.gz into adapter JSON records"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Reuse the cached variant_summary.txt.gz and never touch the network",
    )
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=5000,
        help="Maximum number of deduplicated records to write (default: 5000)",
    )
    args = parser.parse_args(argv)

    cache = CACHE_PATH
    if not cache.is_file():
        if args.offline:
            print(f"--offline requires a cached download at {cache}", file=sys.stderr)
            return 1
        print(f"Downloading {DEFAULT_URL}\n  -> {cache}", flush=True)
        download_variant_summary(DEFAULT_URL, cache)
    elif args.offline:
        print(f"Using cached {cache}", flush=True)
    else:
        print(f"Using cached {cache} (pass --offline to forbid network access)", flush=True)

    if not _is_gzip(cache):
        print(f"Cached file is not gzip-compressed: {cache}", file=sys.stderr)
        return 1

    with gzip.open(cache, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        records = convert_rows(iter_variant_rows(handle), limit=args.limit)

    if not records:
        print("No matching ClinVar records found", file=sys.stderr)
        return 1

    output = OUTPUT_PATH
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_suffix(output.suffix + ".tmp")
    partial.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    partial.replace(output)
    print(f"Wrote {len(records)} ClinVar records to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
