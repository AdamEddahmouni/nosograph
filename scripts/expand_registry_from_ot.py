#!/usr/bin/env python
"""Append missing Open Targets diseases to the curated registry.

The registry is source-saturated: re-harvesting the same Open Targets release
adds no genes, drugs or pathways. The one real breadth lever is the diseases in
that release which the registry never admitted. This script reads the local
bulk disease table, keeps EFO/MONDO entries (disease ontologies; HP, GO, OBA and
MP are phenotypes, processes or measurements), dedupes by identifier and by
name against the existing registry, and appends entries.

It is bounded and reversible: ``--dry-run`` reports, ``--limit`` caps a batch,
and nothing is written without the explicit write path.

Example::

    python scripts/expand_registry_from_ot.py --limit 200
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from med_research.diseases.registry_quality import should_refuse_new_scaffold
from med_research.diseases.scaffold import (
    load_disease_registry,
    sanitize_id,
    save_disease_registry,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BULK_ROOT = REPO_ROOT / "data" / "bulk" / "opentargets" / "25.03"
DEFAULT_REGISTRY = REPO_ROOT / "src" / "med_research" / "diseases" / "disease_registry.json"

#: Disease ontologies only. HP/MP are phenotypes, GO are processes, OBA measurements.
ALLOWED_PREFIXES = ("EFO", "MONDO")
RESOLUTION_SOURCE = "opentargets_bulk_25.03"

#: Name shapes that are measurements or responses, not diseases, even under EFO.
_NON_DISEASE_PREFIXES = ("response to ",)
_NON_DISEASE_SUFFIXES = (" measurement",)


def _is_disease_name(name: str) -> bool:
    lowered = name.strip().lower()
    return not lowered.startswith(_NON_DISEASE_PREFIXES) and not lowered.endswith(
        _NON_DISEASE_SUFFIXES
    )


def _normalized_id(value: object) -> str:
    return str(value or "").strip().upper().replace(":", "_")


def _name_key(value: object) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def collect_candidates(bulk_root: Path) -> list[dict[str, str]]:
    """Eligible registry entries from the bulk release, in name order."""
    connection = duckdb.connect()
    disease_glob = str(bulk_root / "disease" / "*.parquet")
    association_glob = str(bulk_root / "association_overall_direct" / "*.parquet")
    associated = {
        _normalized_id(row[0])
        for row in connection.execute(
            f"select distinct diseaseId from read_parquet('{association_glob}')"
        ).fetchall()
        if row[0]
    }
    rows = connection.execute(
        f"select id, name, therapeuticAreas from read_parquet('{disease_glob}')"
    ).fetchall()

    registry = load_disease_registry()
    known_ids: set[str] = set()
    known_names: set[str] = set()
    known_slugs: set[str] = set()
    for entry in registry:
        for field in ("efo_id", "mondo_id"):
            if entry.get(field):
                known_ids.add(_normalized_id(entry[field]))
        known_names.add(_name_key(entry.get("name")))
        known_slugs.add(str(entry.get("id") or ""))

    seen_names = set(known_names)
    candidates: list[dict[str, str]] = []
    for raw_id, raw_name, therapeutic_areas in rows:
        ot_id = _normalized_id(raw_id)
        if not ot_id or ot_id not in associated:
            continue
        if ot_id in known_ids:
            continue
        prefix = ot_id.split("_", 1)[0]
        if prefix not in ALLOWED_PREFIXES:
            continue
        name = str(raw_name or "").strip()
        if not name or not _is_disease_name(name) or _name_key(name) in seen_names:
            continue
        seen_names.add(_name_key(name))
        slug = sanitize_id(name)
        if should_refuse_new_scaffold(slug):
            continue
        if slug in known_slugs:
            slug = f"{slug}_{prefix.lower()}"
        known_slugs.add(slug)
        areas = therapeutic_areas or []
        category = sanitize_id(str(areas[0])) if areas else "opentargets"
        entry = {
            "id": slug,
            "name": name,
            "category": category,
            "efo_id": ot_id if prefix == "EFO" else "",
            "mondo_id": ot_id.replace("_", ":", 1) if prefix == "MONDO" else "",
            "resolution_confidence": "1.0",
            "resolution_source": RESOLUTION_SOURCE,
        }
        candidates.append(entry)
    return sorted(candidates, key=lambda entry: entry["name"].lower())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bulk-root", type=Path, default=DEFAULT_BULK_ROOT)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--limit", type=int, help="Maximum entries to append in this run")
    parser.add_argument("--dry-run", action="store_true", help="Report without writing")
    args = parser.parse_args(argv)

    candidates = collect_candidates(args.bulk_root)
    selected = candidates[: args.limit] if args.limit else candidates
    print(
        json.dumps(
            {
                "eligible_total": len(candidates),
                "selected": len(selected),
                "dry_run": args.dry_run,
                "registry": str(args.registry),
                "examples": [
                    {
                        "id": entry["id"],
                        "name": entry["name"],
                        "efo_id": entry["efo_id"],
                        "mondo_id": entry["mondo_id"],
                    }
                    for entry in selected[:5]
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    if args.dry_run or not selected:
        return 0
    registry = load_disease_registry(args.registry)
    save_disease_registry(registry + selected, args.registry)
    print(f"appended {len(selected)} entries; registry now {len(registry) + len(selected)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
