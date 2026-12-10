#!/usr/bin/env python
"""Run the drug-repurposing signature-inversion experiment (#91).

Question: do drugs with a known indication for a disease invert that disease's
expression signature better than drugs indicated for other diseases?

Workflow (the trust layer in action):

1. Load the curated expression consensus for the diseases that have one, and
   fetch each disease's known drugs (targets + mechanism) from Open Targets,
   cached under ``src/data/``; ``--offline`` refuses the network.
2. Pre-register the contract from the design (AUC bar, significance bar,
   precision bar) before scoring anything.
3. Score every drug against every disease signature (directional inversion),
   evaluate leave-one-out AUC + permutation p-values against the known
   indications, write the results artifact and append to the claims ledger.

Example::

    python scripts/run_repurposing_inversion.py --permutations 200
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
from med_research.biomed.signature_inversion import evaluate_repurposing
from med_research.diseases.scaffold import fetch_ot_known_drugs
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "repurposing_inversion"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def registry_mondo_ids() -> dict[str, str]:
    """Map each curated module slug to a MONDO CURIE from the disease registry."""
    from med_research.diseases.identifiers import CI_VALIDATED_DISEASES
    from med_research.diseases.scaffold import load_disease_registry

    mapping: dict[str, str] = {}
    for entry in load_disease_registry():
        slug = entry.get("id")
        if slug not in CI_VALIDATED_DISEASES:
            continue
        for field in ("mondo_id", "efo_id"):
            value = str(entry.get(field) or "").strip().upper().replace("_", ":")
            if value.startswith("MONDO:"):
                mapping[str(slug)] = value
                break
    return mapping


def load_known_drugs(
    disease_id: str,
    mondo_id: str | None,
    *,
    cache_dir: Path,
    max_drugs: int,
    offline: bool,
) -> dict[str, Any]:
    """Return the cached Open Targets drug payload, fetching it when allowed."""
    cache_path = cache_dir / f"{disease_id}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    if offline:
        raise SystemExit(
            f"--offline requested but no cached Open Targets drugs for '{disease_id}' "
            f"at {cache_path}"
        )
    drugs = fetch_ot_known_drugs(mondo_id.replace(':', '_'), max_drugs=max_drugs) if mondo_id else []
    payload = {
        "disease_id": disease_id,
        "mondo_id": mondo_id,
        "retrieved_at": iso_utc(),
        "drugs": drugs,
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return payload


def build_contract(
    *,
    diseases: list[str],
    drug_count: int,
    permutations: int,
    seed: int,
    k: int,
    retrieved: dict[str, str],
) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    return HypothesisContract(
        title="Signature inversion ranks known indications above other drugs",
        question=(
            "For each disease with a curated expression consensus, do drugs with a "
            "known indication invert that disease's signature better than drugs "
            "indicated for other diseases (leave-one-out AUC)?"
        ),
        rationale=(
            "A repurposing score is only credible if it recovers indications we "
            "already know. The leave-one-out design keeps the evaluated disease's "
            "positives out of every other disease's positive set, and the "
            "permutation null fixes the class sizes."
        ),
        data_sources=[
            "Open Targets Platform known drugs (targets + mechanism, cached under src/data/)",
            "curated GEO expression consensus (pipeline.gene_expression.geo)",
            "disease modules: " + ", ".join(diseases),
            f"{drug_count} unique drugs across the indication sets",
            *[f"{name} retrieved_at {stamp}" for name, stamp in sorted(retrieved.items())],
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
                statement="At least half of the diseases beat their permutation null at p<=0.05",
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
            name="random drug ranking",
            description="Permutation null with the same positive/negative class sizes; AUC 0.5.",
        ),
        metrics=[
            MetricSpec(
                name="mean_auc",
                definition="Mean leave-one-out AUC of known-indication drugs vs the rest.",
            ),
            MetricSpec(
                name="fraction_significant",
                definition="Fraction of diseases whose AUC beats the permutation null at p<=0.05.",
            ),
            MetricSpec(
                name="mean_precision_at_k",
                definition=f"Mean over diseases of known drugs among the top {k} scored.",
            ),
        ],
        controls=Controls(
            positive="A drug indicated for a disease should score highest on that disease's signature.",
            negative=(
                "Permutation null: drug labels are shuffled while keeping the number of "
                "positives per disease."
            ),
            confounders=[
                "known indications mix approved and investigational drugs",
                "OT target annotations are incomplete for biologics",
                "mechanism direction is parsed from free text; ambiguous entries score 0",
                "the consensus signature is not a patient-level measurement",
            ],
        ),
        analysis_plan=(
            "Directional inversion score per (drug, disease): up genes hit by inhibitors "
            "and down genes hit by agonists count positive, the opposite negative. Rank "
            "all drugs per disease, compute the AUC of known indications vs the rest and "
            "a 200-permutation p-value, then evaluate the aggregate metrics against the "
            "pre-registered thresholds."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    diseases = curated_disease_ids() + ["tuberculosis"]
    mondo_ids = registry_mondo_ids()

    retrieved: dict[str, str] = {}
    indications: dict[str, set[str]] = {}
    drug_profiles: dict[str, dict[str, Any]] = {}
    for disease_id in diseases:
        payload = load_known_drugs(
            disease_id,
            mondo_ids.get(disease_id),
            cache_dir=args.cache_dir,
            max_drugs=args.max_drugs,
            offline=args.offline,
        )
        drugs = payload.get("drugs") or []
        retrieved[disease_id] = str(payload.get("retrieved_at") or "unknown")
        indications[disease_id] = set()
        for drug in drugs:
            drug_id = str(drug.get("id") or "")
            if not drug_id:
                continue
            indications[disease_id].add(drug_id)
            profile = drug_profiles.setdefault(
                drug_id, {"targets": [], "mechanism": "", "name": drug.get("name") or drug_id}
            )
            for target in drug.get("targets") or []:
                if target not in profile["targets"]:
                    profile["targets"].append(target)
            if not profile["mechanism"] and drug.get("mechanism"):
                profile["mechanism"] = drug["mechanism"]

    signatures = {
        disease_id: signature
        for disease_id, signature in load_expression_consensus(diseases).items()
        if signature
    }

    contract = build_contract(
        diseases=diseases,
        drug_count=len(drug_profiles),
        permutations=args.permutations,
        seed=args.seed,
        k=args.k,
        retrieved=retrieved,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    evaluation = evaluate_repurposing(
        drug_profiles,
        signatures,
        indications,
        permutations=args.permutations,
        seed=args.seed,
        k=args.k,
    )
    aggregate = evaluation["aggregate"]

    results_path = args.output_dir / f"repurposing_inversion_{contract.contract_id}.json"
    results_payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "parameters": {
            "permutations": args.permutations,
            "seed": args.seed,
            "k": args.k,
            "max_drugs": args.max_drugs,
        },
        "aggregate": aggregate,
        "per_disease": evaluation["per_disease"],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(results_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    ledger = ClaimsLedger(args.output_dir / "claims_ledger.jsonl")
    record = ledger.append(
        contract,
        observed={
            "mean_auc": aggregate["mean_auc"],
            "fraction_significant": aggregate["fraction_significant"],
            "mean_precision_at_k": aggregate["mean_precision_at_k"],
        },
        summary=(
            f"Signature-inversion repurposing over {aggregate['evaluated_diseases']} diseases "
            f"and {aggregate['drugs']} drugs: mean AUC {aggregate['mean_auc']:.3f}, "
            f"{aggregate['fraction_significant']:.2f} significant at p<=0.05, "
            f"mean precision@{args.k} {aggregate['mean_precision_at_k']:.3f}, "
            f"top-1 known {aggregate['top1_positive_fraction']:.2f}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "per-disease LOO enrichment")],
        limitations=[
            "Known indications are a proxy for truth and include investigational drugs.",
            "Target-based inversion assumes the annotated mechanism direction.",
            "An AUC above chance is recovery of known indications, not proof of new ones.",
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
        "per_disease": evaluation["per_disease"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--permutations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--max-drugs", type=int, default=60)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--offline", action="store_true", help="use cached Open Targets data only")
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
