"""Summary-statistics input/output helpers for Mendelian randomization.

Accepts the flat table shape expected by
``med_research.pipeline.mendelian_randomization.harmonize``: one row per SNP
with exposure and outcome beta/standard-error/allele columns. CSV, TSV and
JSON (a list of records or an object with a ``snps`` list) are supported.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def load_summary_stats(path: str | Path) -> list[dict[str, Any]]:
    """Load summary statistics from a CSV, TSV or JSON file.

    Raises:
        ValueError: The suffix is unsupported or the JSON payload is not a
            list of records.
    """
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        with source.open(newline="", encoding="utf-8-sig") as handle:
            return [dict(row) for row in csv.DictReader(handle, delimiter=delimiter)]

    if suffix == ".json":
        payload = json.loads(source.read_text(encoding="utf-8"))
        if isinstance(payload, Mapping):
            payload = payload.get("snps") or payload.get("records") or payload.get("data")
        if not isinstance(payload, list):
            raise ValueError("JSON summary statistics must be a list or contain a 'snps' list")
        return [dict(item) for item in payload if isinstance(item, Mapping)]

    raise ValueError(f"Unsupported summary-statistics format: {suffix!r} (use CSV, TSV or JSON)")


def write_json(result: Mapping[str, Any], path: str | Path) -> Path:
    """Write a JSON report and return its path (parent directories created)."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return destination
