"""Command-line entry point for the meta-analysis engine.

Usage::

    python -m med_research.pipeline.meta_analysis \
        --input studies.csv --output meta_report.json

The input table has one row per study with an ``effect`` and ``se`` (or
``variance``) column plus optional ``study``, ``group`` and moderator
columns (CSV, TSV or JSON).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from med_research.pipeline.meta_analysis.engine import run_meta_analysis
from med_research.pipeline.meta_analysis.io import load_meta_data, write_json
from med_research.pipeline.meta_analysis.report import render_markdown


def main(argv: list[str] | None = None) -> int:
    """Run the meta-analysis from files; return 0 for a completed analysis."""

    parser = argparse.ArgumentParser(
        description="Fixed/random-effects meta-analysis with heterogeneity and bias diagnostics"
    )
    parser.add_argument("--input", required=True, help="CSV/TSV/JSON table with one row per study")
    parser.add_argument("--output", help="Write the report here instead of stdout")
    parser.add_argument("--effect", default="effect", help="Effect column")
    parser.add_argument("--se", default="se", help="Standard-error column")
    parser.add_argument("--variance", default="variance", help="Variance column (se fallback)")
    parser.add_argument("--study", default="study", help="Study-name column")
    parser.add_argument("--group", default="group", help="Group column for subgroup analysis")
    parser.add_argument(
        "--moderators",
        help="Comma-separated moderator columns for meta-regression",
    )
    parser.add_argument(
        "--measure",
        choices=["or", "rr", "rd", "md", "smd", "z", "logit", "ft"],
        help="Effect measure label used to annotate the summary",
    )
    parser.add_argument(
        "--tau2",
        choices=["dl", "pm", "ml", "reml"],
        default="reml",
        help="Between-study variance estimator",
    )
    parser.add_argument("--no-hksj", action="store_true", help="Use Wald instead of HKSJ inference")
    parser.add_argument("--no-prediction", action="store_true", help="Skip the prediction interval")
    parser.add_argument("--no-loo", action="store_true", help="Skip leave-one-out diagnostics")
    parser.add_argument("--no-bias", action="store_true", help="Skip publication-bias tests")
    parser.add_argument("--no-subgroups", action="store_true", help="Skip subgroup analysis")
    parser.add_argument("--no-regression", action="store_true", help="Skip meta-regression")
    parser.add_argument("--level", type=float, default=0.95, help="Confidence level")
    parser.add_argument(
        "--format",
        choices=["json", "markdown"],
        default="json",
        help="Output format",
    )
    args = parser.parse_args(argv)

    records = load_meta_data(args.input)
    result = run_meta_analysis(
        records,
        effect=args.effect,
        se=args.se,
        variance=args.variance,
        study=args.study,
        group=args.group,
        moderators=(
            [name.strip() for name in args.moderators.split(",") if name.strip()]
            if args.moderators
            else None
        ),
        measure=args.measure,
        tau2_method=args.tau2,
        hksj=not args.no_hksj,
        level=args.level,
        prediction=not args.no_prediction,
        leave_one_out_analysis=not args.no_loo,
        publication_bias=not args.no_bias,
        subgroup_test=not args.no_subgroups,
        meta_regression_test=not args.no_regression,
    )

    if args.format == "markdown":
        rendered = render_markdown(result)
        if args.output:
            destination = Path(args.output)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(rendered, encoding="utf-8")
        else:
            print(rendered)
    elif args.output:
        write_json(result, args.output)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("status") == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
