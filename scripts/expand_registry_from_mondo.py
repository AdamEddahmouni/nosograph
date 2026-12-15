#!/usr/bin/env python
"""Append evidence-backed MONDO diseases to the curated registry.

The registry now covers every Open Targets disease id from the local release. The
next source is MONDO itself: the local biomedical store holds 36,082 MONDO terms.
Adding all of them would create empty shells, so this script admits only
non-obsolete terms that already have evidence - HPOA phenotype claims or Orphanet
phenotype annotations - and are not already present by id or name.

Bounded and reversible: ``--dry-run`` reports, ``--limit`` caps a batch.

Example::

    python scripts/expand_registry_from_mondo.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from med_research.diseases.registry_quality import should_refuse_new_scaffold
from med_research.diseases.scaffold import (
    load_disease_registry,
    sanitize_id,
    save_disease_registry,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STORE = REPO_ROOT / "data" / "biomedical.sqlite3"
DEFAULT_REGISTRY = REPO_ROOT / "src" / "med_research" / "diseases" / "disease_registry.json"
RESOLUTION_SOURCE = "mondo_store_with_evidence"


def _name_key(value: object) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def collect_candidates(store_path: Path) -> list[dict[str, str]]:
    """Evidence-backed MONDO entries absent from the registry, in name order."""
    registry = load_disease_registry(DEFAULT_REGISTRY)
    known_ids: set[str] = set()
    known_names: set[str] = set()
    known_slugs: set[str] = set()
    for entry in registry:
        for field in ("efo_id", "mondo_id"):
            value = str(entry.get(field) or "").strip().upper().replace("_", ":")
            if value:
                known_ids.add(value)
        known_names.add(_name_key(entry.get("name")))
        known_slugs.add(str(entry.get("id") or ""))

    connection = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
    try:
        latest: dict[str, tuple[str, bool]] = {}
        for curie, label, obsolete in connection.execute(
            "select e.primary_curie, r.label, r.obsolete "
            "from entities e join entity_revisions r on r.entity_id = e.id "
            "where e.primary_curie like 'MONDO:%' order by r.rowid"
        ):
            latest[curie] = (label or "", bool(obsolete))
        phenotype_subjects = {
            row[0]
            for row in connection.execute(
                "select distinct subject_curie from claims where predicate = 'HAS_PHENOTYPE'"
            )
        }
        orphanet_subjects: set[str] = set()
        try:
            from med_research.diseases.orphanet import load_orphanet_phenotypes

            disorders = load_orphanet_phenotypes()
            if disorders:
                for mondo, orpha in connection.execute(
                    "SELECT m.subject_curie, m.object_curie FROM entity_mappings m "
                    "JOIN resource_snapshots s ON s.id = m.snapshot_id "
                    "WHERE s.resource_name = 'mondo' AND m.subject_curie LIKE 'MONDO:%' "
                    "AND m.object_curie LIKE 'ORPHANET:%'"
                ):
                    if str(orpha).split(":", 1)[1] in disorders:
                        orphanet_subjects.add(str(mondo))
        except Exception:  # noqa: BLE001 - Orphanet is an optional enrichment
            orphanet_subjects = set()
    finally:
        connection.close()

    candidates: list[dict[str, str]] = []
    for curie, (label, obsolete) in latest.items():
        if obsolete or curie in known_ids:
            continue
        if curie not in phenotype_subjects and curie not in orphanet_subjects:
            continue
        name = label.strip()
        key = _name_key(name)
        if not name or key in known_names:
            continue
        slug = sanitize_id(name)
        if should_refuse_new_scaffold(slug):
            continue
        if slug in known_slugs:
            slug = f"{slug}_mondo"
        known_names.add(key)
        known_slugs.add(slug)
        candidates.append(
            {
                "id": slug,
                "name": name,
                "category": "mondo",
                "efo_id": "",
                "mondo_id": curie,
                "resolution_confidence": "1.0",
                "resolution_source": RESOLUTION_SOURCE,
            }
        )
    return sorted(candidates, key=lambda entry: entry["name"].lower())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--limit", type=int, help="Maximum entries to append in this run")
    parser.add_argument("--dry-run", action="store_true", help="Report without writing")
    args = parser.parse_args(argv)

    candidates = collect_candidates(args.store)
    selected = candidates[: args.limit] if args.limit else candidates
    print(
        json.dumps(
            {
                "eligible_total": len(candidates),
                "selected": len(selected),
                "dry_run": args.dry_run,
                "examples": [
                    {"id": entry["id"], "name": entry["name"], "mondo_id": entry["mondo_id"]}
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
