#!/usr/bin/env python
"""Retrieve and pin a persistent PubMed corpus snapshot for a disease.

Runs the disease's configured ``PUBMED_QUERIES`` through Europe PMC (no NCBI
key required), maps the module's genes onto the results, and writes the
snapshot to ``data/bulk/pubmed/<disease>.json`` -- the file the PubMed sync
picks up as its operator artifact (the "hybrid" mode: retrieve once, then pin).

Usage::

    python scripts/fetch_pubmed_corpus.py --disease sle --max-per-query 50

Then run the sync as usual::

    med-research biomed sync pubmed --dry-run
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from med_research.pipeline.literature_mining.corpus_snapshot import build_corpus_snapshot

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "bulk" / "pubmed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disease", default="sle")
    parser.add_argument("--max-per-query", type=int, default=50)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--output", type=Path, help="explicit file (default: <output-dir>/<disease>.json)"
    )
    args = parser.parse_args(argv)

    snapshot = build_corpus_snapshot(args.disease, max_per_query=args.max_per_query)
    output = args.output or (args.output_dir / f"{args.disease}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    entry = next(iter(snapshot["diseases"].values()))
    articles = entry["articles"]
    with_genes = sum(1 for article in articles if article["genes"])
    print(f"wrote {output}")
    print(f"  disease: {entry['disease_name']} ({entry.get('mondo_id') or 'no MONDO id'})")
    print(f"  articles: {len(articles)} | with gene mentions: {with_genes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
