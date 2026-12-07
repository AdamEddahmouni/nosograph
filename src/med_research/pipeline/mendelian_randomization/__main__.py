"""Command-line entry point for the Mendelian randomization engine.

Usage::

    python -m med_research.pipeline.mendelian_randomization \
        --input summary_stats.csv --output mr_report.json

The input table needs one row per SNP with ``snp``, ``beta_exposure``,
``se_exposure``, ``beta_outcome``, ``se_outcome``, ``ea_exposure``,
``oa_exposure``, ``ea_outcome`` and ``oa_outcome`` columns (plus optional
``eaf_exposure``/``eaf_outcome`` for palindromic SNPs).
"""

from __future__ import annotations

import argparse
import json
import sys

from med_research.pipeline.mendelian_randomization.engine import (
    run_mendelian_randomization,
)
from med_research.pipeline.mendelian_randomization.io import load_summary_stats, write_json


def main(argv: list[str] | None = None) -> int:
    """Run the MR engine from files; return 0 only for a completed analysis."""
    parser = argparse.ArgumentParser(
        description="Two-sample Mendelian randomization from summary statistics"
    )
    parser.add_argument(
        "--input",
        required=True,
        help="CSV/TSV/JSON table with exposure and outcome columns per SNP",
    )
    parser.add_argument("--output", help="Write the JSON report here instead of stdout")
    parser.add_argument(
        "--nboot", type=int, default=1000, help="Weighted-median bootstrap replicates"
    )
    parser.add_argument("--seed", type=int, default=0, help="Bootstrap seed")
    parser.add_argument(
        "--palindromic",
        choices=["drop_ambiguous", "drop_all", "keep"],
        default="drop_ambiguous",
        help="Palindromic-SNP policy",
    )
    parser.add_argument(
        "--no-orient",
        action="store_true",
        help="Keep exposure effect signs as provided",
    )
    parser.add_argument(
        "--methods",
        default="ivw,mr_egger,weighted_median",
        help="Comma-separated subset of ivw,mr_egger,weighted_median",
    )
    args = parser.parse_args(argv)

    records = load_summary_stats(args.input)
    result = run_mendelian_randomization(
        records,
        palindromic=args.palindromic,
        orient_exposure=not args.no_orient,
        methods=tuple(method.strip() for method in args.methods.split(",") if method.strip()),
        nboot=args.nboot,
        seed=args.seed,
    )
    if args.output:
        write_json(result, args.output)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("status") == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
