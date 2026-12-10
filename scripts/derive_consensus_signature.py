#!/usr/bin/env python
"""Derive a consensus expression signature from GEO raw count files.

Reads per-sample gene-level count files (``<GSM>_<patient>_T<n>.txt.gz``) from
a GEO ``RAW.tar`` extraction and writes a provenance-carrying JSON artifact to
``src/med_research/pipeline/gene_expression/consensus/<disease>.json``. The
artifact is picked up automatically by
:mod:`med_research.pipeline.gene_expression.geo` and makes the disease part of
``CURATED_CONSENSUS_DISEASES`` (the L3 gate).

Example (tuberculosis, GSE279063)::

    # once: download and extract the RAW archive into src/data/l3_tuberculosis/raw
    python scripts/derive_consensus_signature.py \
        --disease tuberculosis \
        --raw-dir src/data/l3_tuberculosis/raw \
        --case T0 --control T6 \
        --geo-accession GSE279063 --platform GPL16791 \
        --contrast "active pulmonary TB at diagnosis vs post-treatment cure, paired by patient"
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from med_research.pipeline.gene_expression.geo_consensus import (
    derive_consensus,
    load_count_files,
)
from med_research.timeutil import utc_today

DEFAULT_OUTPUT_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "med_research"
    / "pipeline"
    / "gene_expression"
    / "consensus"
)


def run(args: argparse.Namespace) -> Path:
    samples = load_count_files(args.raw_dir)
    if not samples:
        raise SystemExit(f"no count files found under {args.raw_dir}")
    signature = derive_consensus(
        samples,
        case=args.case,
        control=args.control,
        min_patients=args.min_patients,
        min_abs_log2=args.min_abs_log2,
        min_consistency=args.min_consistency,
        min_abs_t=args.min_abs_t,
        top_n=args.top_n,
    )
    payload = {
        "disease_id": args.disease,
        "source": signature["provenance"]["source"],
        "provenance": {
            **signature["provenance"],
            "geo_accession": args.geo_accession,
            "platform": args.platform,
            "contrast": args.contrast,
            "derived_by": "scripts/derive_consensus_signature.py",
            "derived_at": utc_today().isoformat(),
            "limitations": [
                "single cohort; treatment effect and disease effect are confounded",
                f"contrast is {args.case} vs {args.control}, not disease vs healthy",
                "gene-level counts as published by the submitters",
                "CPM normalization does not correct library-composition shifts "
                "(e.g. globin or cell-composition changes)",
            ],
        },
        "upregulated": signature["upregulated"],
        "downregulated": signature["downregulated"],
    }
    output = args.output or (args.output_dir / f"{args.disease}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disease", required=True, help="disease slug, e.g. tuberculosis")
    parser.add_argument("--raw-dir", type=Path, required=True, help="extracted GEO RAW files")
    parser.add_argument("--case", default="T0", help="case timepoint/condition")
    parser.add_argument("--control", default="T6", help="control timepoint/condition")
    parser.add_argument("--geo-accession", required=True)
    parser.add_argument("--platform", default="")
    parser.add_argument("--contrast", default="")
    parser.add_argument("--min-patients", type=int, default=3)
    parser.add_argument("--min-abs-log2", type=float, default=0.5)
    parser.add_argument("--min-consistency", type=float, default=0.6)
    parser.add_argument("--min-abs-t", type=float, default=3.0)
    parser.add_argument("--top-n", type=int, default=40)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output", type=Path, help="explicit output file")
    args = parser.parse_args(argv)
    output = run(args)
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
