#!/usr/bin/env python
"""Re-run signature inversion with structured mechanism directions (#199).

Follow-up to ``hyp_6fe620adc102`` (refuted: mean AUC 0.528). The inversion score
used one direction parsed from free-text mechanism for every target of a drug.
This run resolves a direction per named target, discounts early development
phases, and reports how much of the drug-target surface is explicitly resolved.

The design (leave-one-out AUC, permutation null, precision@k) and its bars are
identical to the original, and the contract is registered before scoring.

Example::

    python scripts/run_repurposing_inversion_structured.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.gwas_expression_convergence import load_expression_consensus
from med_research.biomed.mechanism_map import curated_disease_ids
from med_research.biomed.research_contract import (
    Baseline,
    ClaimsLedger,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    artifact_ref,
    pre_register,
)
from med_research.biomed.signature_inversion import (
    direction_coverage,
    evaluate_repurposing,
    inversion_score_structured,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "repurposing_inversion"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def load_cached_drugs(cache_dir: Path) -> dict[str, dict[str, Any]]:
    """Read every cached per-disease Open Targets drug payload."""
    payloads: dict[str, dict[str, Any]] = {}
    for path in sorted(cache_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("drugs"):
            payloads[str(payload.get("disease_id") or path.stem)] = payload
    return payloads


def build_profiles(payloads: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Union drug profiles across diseases, keeping the strongest metadata."""
    profiles: dict[str, dict[str, Any]] = {}
    for payload in payloads.values():
        for drug in payload.get("drugs", []):
            drug_id = str(drug.get("id") or "")
            if not drug_id:
                continue
            profile = profiles.setdefault(
                drug_id,
                {"targets": set(), "mechanism": "", "phase": "", "type": ""},
            )
            profile["targets"].update(str(t).upper() for t in drug.get("targets") or [])
            if not profile["mechanism"] and drug.get("mechanism"):
                profile["mechanism"] = str(drug["mechanism"])
            if not profile["phase"] and drug.get("phase"):
                profile["phase"] = str(drug["phase"])
            if not profile["type"] and drug.get("type"):
                profile["type"] = str(drug["type"])
    for profile in profiles.values():
        profile["targets"] = sorted(profile["targets"])
    return profiles


def build_indications(payloads: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    indications: dict[str, set[str]] = {}
    for disease_id, payload in payloads.items():
        ids = {str(drug.get("id")) for drug in payload.get("drugs", []) if drug.get("id")}
        if ids:
            indications[disease_id] = ids
    return indications


def build_contract(*, diseases: list[str], drug_count: int, permutations: int, seed: int, k: int):
    return HypothesisContract(
        title="Structured mechanism directions improve signature-inversion ranking",
        question=(
            "For each disease with a curated expression consensus, does per-target mechanism "
            "direction plus a development-phase discount rank known indications above other "
            "drugs better than one global direction per drug?"
        ),
        rationale=(
            "The original inversion (hyp_6fe620adc102) applied one parsed direction to every "
            "target of a drug. A multi-target drug often inhibits one target and activates "
            "another, so the global direction is wrong for part of its target set. Resolving a "
            "direction per named target, and discounting early phases, should reduce that noise."
        ),
        data_sources=[
            "Open Targets known drugs cached under src/data/repurposing_inversion",
            "curated expression consensus (pipeline.gene_expression.geo)",
            "disease modules: " + ", ".join(diseases),
            f"{drug_count} unique drugs across the indication sets",
            f"permutations={permutations}; seed={seed}; k={k}",
        ],
        predictions=[
            Prediction(
                statement="Mean leave-one-out AUC is at least 0.60",
                metric="mean_auc",
                direction="at_least",
                threshold=0.60,
            ),
            Prediction(
                statement="At least half of the evaluated diseases beat their permutation null",
                metric="fraction_significant",
                direction="at_least",
                threshold=0.5,
            ),
            Prediction(
                statement=f"Mean precision@{k} is at least 0.40",
                metric="mean_precision_at_k",
                direction="at_least",
                threshold=0.40,
            ),
        ],
        baseline=Baseline(
            name="global free-text direction",
            description="One direction per drug, applied to every target (hyp_6fe620adc102).",
        ),
        metrics=[
            MetricSpec(
                name="mean_auc",
                definition="Mean leave-one-out AUC of inversion scores against known indications.",
            ),
            MetricSpec(
                name="fraction_significant",
                definition="Fraction of diseases whose AUC beats the permutation null at p<=0.05.",
            ),
            MetricSpec(
                name="mean_precision_at_k",
                definition=f"Mean fraction of the top {k} drugs that are known indications.",
            ),
            MetricSpec(
                name="resolved_target_fraction",
                definition="Fraction of drug-target pairs with an explicit resolved action.",
            ),
        ],
        controls=Controls(
            positive="Known indications are the positive class in every disease.",
            negative=(
                "Permutation null: drug labels are resampled with the class sizes fixed, "
                "so an AUC is only significant when the ranking beats a random label."
            ),
            confounders=[
                "drug indications in the cache come from the same Open Targets source",
                "expression consensus is literature-curated, not a differential-expression result",
                "phase is missing for many drugs, so its discount is neutral there",
            ],
        ),
        analysis_plan=(
            "Score every drug against every disease signature with per-target actions and a "
            "phase discount, then run the identical leave-one-out AUC, permutation p-value and "
            "precision@k as the original. Report direction coverage so a gain cannot come from "
            "silently dropping unresolved targets."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    diseases = curated_disease_ids()
    payloads = load_cached_drugs(args.cache_dir)
    if not payloads:
        raise SystemExit(f"no cached drug payloads under {args.cache_dir}")
    profiles = build_profiles(payloads)
    indications = build_indications(payloads)
    signatures = load_expression_consensus([d for d in diseases if d in payloads])
    if not signatures:
        raise SystemExit("no disease has both a cached drug payload and an expression consensus")

    contract = build_contract(
        diseases=sorted(payloads),
        drug_count=len(profiles),
        permutations=args.permutations,
        seed=args.seed,
        k=args.k,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    def scorer(profile, signature):
        return inversion_score_structured(
            profile.get("targets") or [],
            str(profile.get("mechanism") or ""),
            signature,
            phase=profile.get("phase") or None,
        )

    result = evaluate_repurposing(
        profiles,
        signatures,
        indications,
        permutations=args.permutations,
        seed=args.seed,
        k=args.k,
        scorer=scorer,
    )
    coverage = direction_coverage(profiles)
    aggregate = {**result["aggregate"], **coverage}

    results_path = args.output_dir / f"repurposing_structured_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {"permutations": args.permutations, "seed": args.seed, "k": args.k},
        "aggregate": aggregate,
        "per_disease": result["per_disease"],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed={
            "mean_auc": aggregate["mean_auc"],
            "fraction_significant": aggregate["fraction_significant"],
            "mean_precision_at_k": aggregate["mean_precision_at_k"],
            "resolved_target_fraction": aggregate["resolved_fraction"],
        },
        summary=(
            f"Structured inversion: mean AUC {aggregate['mean_auc']:.3f}, "
            f"{aggregate['fraction_significant']:.3f} of diseases significant, "
            f"precision@{args.k} {aggregate['mean_precision_at_k']:.3f}, "
            f"resolved target pairs {aggregate['resolved_fraction']:.3f}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "structured inversion metrics")],
        limitations=[
            "Same cached Open Targets indications as the original run; not an independent data set.",
            "Phase is absent for many drugs, where the discount is neutral.",
            "AUC measures recovery of known indications, not therapeutic validity.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "aggregate": aggregate,
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--permutations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
