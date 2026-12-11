#!/usr/bin/env python
"""Report HPOA phenotype-anchor coverage for the curated disease modules (#200).

Exits non-zero when a module has no phenotype claims and no registered absence,
or when a registered absence now has claims (the registry is stale).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from med_research.biomed.phenotype_anchor import (
    HPOA_QUERY,
    check_phenotype_anchors,
    stale_absence_entries,
    unclassified_absences,
)
from med_research.biomed.repository import BiomedicalRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "biomedical.sqlite3"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)

    if not args.db.is_file():
        print(json.dumps({"error": f"store not found: {args.db}"}, indent=2))
        return 2

    repository = BiomedicalRepository(args.db, read_only=True)
    statuses = check_phenotype_anchors(repository)
    report = {
        "store": str(args.db),
        "query": HPOA_QUERY,
        "modules": [status.to_dict() for status in statuses],
        "anchored": sum(1 for status in statuses if status.anchored),
        "registered_absent": sum(1 for status in statuses if status.registered_absent),
        "unclassified_absences": unclassified_absences(statuses),
        "stale_absence_entries": stale_absence_entries(statuses),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["unclassified_absences"] or report["stale_absence_entries"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
