#!/usr/bin/env python
"""Execute the pre-registered NV-3 evidence-calibration contract.

Scores an adjudicated design benchmark with the existing evidence-quality
heuristic, computes overconfidence, discrimination and calibration error, and
appends the observed metrics to the claims ledger. The contract is loaded from
disk and is never edited; its verdict is derived mechanically from the
pre-registered thresholds.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.evidence_calibration import (
    ADJUDICATED_SCORES,
    ADJUDICATION_RATIONALE,
    SCORE_PROTOCOL,
    build_benchmark,
    calibration_metrics,
)
from med_research.biomed.research_contract import ClaimsLedger, artifact_ref, load_contract

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACT = (
    REPO_ROOT
    / "data"
    / "reports"
    / "research"
    / "contracts"
    / "hyp_nv_evidence_calibration.v1.json"
)
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def run(args: argparse.Namespace) -> dict[str, Any]:
    contract = load_contract(args.contract)
    cases = build_benchmark(cases_per_design=args.cases_per_design, seed=args.seed)
    metrics = calibration_metrics(cases)
    observed = metrics.as_observed()

    results_path = args.output_dir / f"nv_evidence_calibration_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {"seed": args.seed, "cases_per_design": args.cases_per_design},
        "benchmark": {
            "cases": metrics.cases,
            "adjudicated_scores": ADJUDICATED_SCORES,
            "adjudication_rationale": ADJUDICATION_RATIONALE,
            "score_protocol": SCORE_PROTOCOL,
        },
        "metrics": metrics.as_dict(),
        "observed": observed,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"Evidence calibration: overconfidence {observed['overconfidence_fraction']:.3f}, "
            f"discrimination AUC {observed['discrimination_auc']:.3f}, "
            f"mean absolute calibration error "
            f"{observed['mean_absolute_calibration_error']:.3f} over "
            f"{metrics.cases} adjudicated cases; positive control={metrics.positive_control}, "
            f"negative control={metrics.negative_control}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "evidence-calibration drill")],
        limitations=[
            "The benchmark is synthetic; design labels come from metadata patterns, not reviewed publications.",
            "The heuristic emits typed dimensions, so the score is the pre-declared monotone summary in SCORE_PROTOCOL.",
            "Adjudicated scores are a rubric, not measurements; overconfidence depends on their absolute scale.",
            "A calibration result on synthetic cases does not establish clinical validity.",
        ],
    )

    return {
        "contract": {"id": contract.contract_id, "hash": contract.content_hash},
        "observed": observed,
        "metrics": metrics.as_dict(),
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--cases-per-design", type=int, default=40)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
