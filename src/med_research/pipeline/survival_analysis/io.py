"""Input/output helpers for survival analysis records and reports."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def load_survival_data(path: str | Path) -> list[dict[str, Any]]:
    """Load subject records from a CSV, TSV or JSON file.

    JSON may be a list of records or an object containing a ``subjects``,
    ``records`` or ``data`` list.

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
            payload = payload.get("subjects") or payload.get("records") or payload.get("data")
        if not isinstance(payload, list):
            raise ValueError("JSON survival data must be a list or contain a 'subjects' list")
        return [dict(item) for item in payload if isinstance(item, Mapping)]

    raise ValueError(f"Unsupported survival data format: {suffix!r} (use CSV, TSV or JSON)")


def write_json(result: Mapping[str, Any], path: str | Path) -> Path:
    """Write a JSON report and return its path (parent directories created)."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result, indent=2, sort_keys=True, default=_json_default) + "\n",
        encoding="utf-8",
    )
    return destination


def _json_default(value: Any) -> Any:
    """Serialize numpy scalars and arrays that leak out of numeric engines."""

    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
