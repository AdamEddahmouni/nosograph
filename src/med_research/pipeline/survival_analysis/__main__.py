"""Command-line entry point for the survival analysis engine.

Usage::

    python -m med_research.pipeline.survival_analysis \
        --input subjects.csv --time time --event event --group arm \
        --covariates age,sex --output survival_report.json

The input table has one row per subject with a follow-up time, an event
indicator and optional group/covariate columns (CSV, TSV or JSON).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from med_research.pipeline.survival_analysis.engine import run_survival_analysis
from med_research.pipeline.survival_analysis.io import load_survival_data, write_json
from med_research.pipeline.survival_analysis.report import render_markdown


def main(argv: list[str] | None = None) -> int:
    """Run the survival analysis from files; return 0 for a completed analysis."""

    parser = argparse.ArgumentParser(description="Kaplan-Meier, log-rank and Cox survival analysis")
    parser.add_argument(
        "--input",
        required=True,
        help="CSV/TSV/JSON table with one row per subject",
    )
    parser.add_argument("--output", help="Write the report here instead of stdout")
    parser.add_argument("--time", default="time", help="Follow-up time column")
    parser.add_argument("--event", default="event", help="Event indicator column")
    parser.add_argument("--group", default="group", help="Group label column")
    parser.add_argument(
        "--covariates",
        help="Comma-separated covariate columns (default: auto-detect numeric)",
    )
    parser.add_argument("--strata", help="Optional column stratifying the log-rank test")
    parser.add_argument("--tau", type=float, help="RMST horizon")
    parser.add_argument(
        "--ties", choices=["efron", "breslow"], default="efron", help="Cox tie handling"
    )
    parser.add_argument(
        "--weight",
        choices=[
            "logrank",
            "gehan",
            "tarone_ware",
            "peto",
            "fleming_harrington",
        ],
        default="logrank",
        help="Log-rank weight variant",
    )
    parser.add_argument("--fh-q", type=float, default=0.0, help="Fleming-Harrington q")
    parser.add_argument("--fh-p", type=float, default=0.0, help="Fleming-Harrington p")
    parser.add_argument(
        "--no-ph-test",
        action="store_true",
        help="Skip the proportional-hazards diagnostics",
    )
    parser.add_argument(
        "--format",
        choices=["json", "markdown"],
        default="json",
        help="Output format",
    )
    args = parser.parse_args(argv)

    records = load_survival_data(args.input)
    result = run_survival_analysis(
        records,
        time=args.time,
        event=args.event,
        group=args.group,
        covariates=(
            [name.strip() for name in args.covariates.split(",") if name.strip()]
            if args.covariates
            else None
        ),
        strata=args.strata,
        tau=args.tau,
        ties=args.ties,
        weight=args.weight,
        fh_q=args.fh_q,
        fh_p=args.fh_p,
        test_proportional_hazards=not args.no_ph_test,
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
