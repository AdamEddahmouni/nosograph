#!/usr/bin/env python
"""Execute the pre-registered NV-2 causal-transportability contract.

Runs a well-posed and a positivity-violating scenario with known ground truth,
compares transported g-computation with naive extrapolation, and appends the
observed metrics to the claims ledger. The contract is loaded from disk and is
never edited; its verdict is derived mechanically from the thresholds.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.research_contract import (
    ClaimsLedger,
    artifact_ref,
    load_contract,
)
from med_research.biomed.transportability import (
    fit_source_model,
    naive_source_ate,
    positivity_violated,
    predict_target_ate,
    simulate_population,
    true_target_ate,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACT = (
    REPO_ROOT
    / "data"
    / "reports"
    / "research"
    / "contracts"
    / "hyp_nv_causal_transportability.v1.json"
)
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def run(args: argparse.Namespace) -> dict[str, Any]:
    contract = load_contract(args.contract)

    source = simulate_population(args.source_n, shift=0.0, seed=args.seed)
    well_posed = simulate_population(args.target_n, shift=0.2, seed=args.seed + 1)
    broken = simulate_population(args.target_n, shift=6.0, seed=args.seed + 2)
    coefficients = fit_source_model(source)

    def biases(target) -> tuple[float, float]:
        truth = true_target_ate(float(target.x.mean()))
        naive = abs(naive_source_ate(source) - truth)
        transported = abs(predict_target_ate(coefficients, target.x) - truth)
        return naive, transported

    well_naive, well_transport = biases(well_posed)
    broken_naive, broken_transport = biases(broken)
    flag_well = positivity_violated(source.x, well_posed.x)
    flag_broken = positivity_violated(source.x, broken.x)

    observed = {
        "transport_bias_ratio": round(broken_transport / broken_naive if broken_naive else 0.0, 4),
        "max_bias_well_posed": round(max(well_naive, well_transport), 4),
        "positivity_diagnostic_correct": 1.0 if (flag_broken and not flag_well) else 0.0,
    }

    results_path = args.output_dir / f"nv_causal_transportability_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {
            "seed": args.seed,
            "source_n": args.source_n,
            "target_n": args.target_n,
        },
        "scenarios": {
            "well_posed": {
                "target_shift": 0.2,
                "naive_bias": round(well_naive, 4),
                "transported_bias": round(well_transport, 4),
                "positivity_flagged": flag_well,
            },
            "broken": {
                "target_shift": 6.0,
                "naive_bias": round(broken_naive, 4),
                "transported_bias": round(broken_transport, 4),
                "positivity_flagged": flag_broken,
            },
        },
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
            f"Causal transportability: transport/naive bias ratio "
            f"{observed['transport_bias_ratio']:.3f} in the broken scenario, "
            f"max well-posed bias {observed['max_bias_well_posed']:.3f}, "
            f"positivity diagnostic correct={bool(observed['positivity_diagnostic_correct'])}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "transportability drill")],
        limitations=[
            "Synthetic data with a correctly specified linear outcome model.",
            "The transported estimate extrapolates the fitted model; the diagnostic only warns.",
        ],
    )

    return {
        "contract": {"id": contract.contract_id, "hash": contract.content_hash},
        "observed": observed,
        "scenarios": payload["scenarios"],
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--source-n", type=int, default=4000)
    parser.add_argument("--target-n", type=int, default=2000)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
