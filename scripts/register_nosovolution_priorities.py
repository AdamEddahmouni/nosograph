#!/usr/bin/env python
"""Register the three NosoVolution priority contracts (idempotent).

The contracts are committed *before* execution, carrying the question,
falsifiable predictions, baseline, metrics and controls from
``docs/nosovolution/research/PRIORITY_PROPOSAL_2026-12.md``. Running this
again is a no-op: an existing contract is never overwritten.
"""

from __future__ import annotations

from pathlib import Path

from med_research.biomed.research_contract import (
    Baseline,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    pre_register,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research" / "contracts"


def _contracts() -> list[HypothesisContract]:
    return [
        HypothesisContract(
            contract_id="hyp_nv_evidence_independence",
            title="Study-lineage deduplication reduces double-counted evidence independence",
            question=(
                "Does a study-lineage graph over PMIDs, DOIs, trial accessions and "
                "variant ids collapse duplicate evidence records that the current "
                "independent_source_count (distinct source_record_id) double-counts?"
            ),
            rationale=(
                "Replication and contradiction counts inherit the engine's source "
                "independence proxy. If the same study arrives under two record ids, "
                "the engine overcounts independent evidence."
            ),
            data_sources=[
                "synthetic corpus with injected duplicates and known-distinct records",
                "imported multi-source biomedical store (descriptive read-out)",
            ],
            predictions=[
                Prediction(
                    statement="At least 90% of injected duplicate pairs collapse",
                    metric="duplicate_collapse_rate",
                    direction="at_least",
                    threshold=0.90,
                ),
                Prediction(
                    statement="No known-distinct pair is merged",
                    metric="false_merge_rate",
                    direction="at_most",
                    threshold=0.0,
                ),
            ],
            baseline=Baseline(
                name="raw source_record_id count",
                description="The engine's current independent-source proxy.",
            ),
            metrics=[
                MetricSpec(
                    name="duplicate_collapse_rate",
                    definition="Collapsed injected duplicates / injected duplicates.",
                ),
                MetricSpec(
                    name="false_merge_rate",
                    definition="Merged known-distinct pairs / known-distinct pairs.",
                ),
                MetricSpec(
                    name="lineage_reduction_fraction",
                    definition="1 - lineage-deduped sources / raw independent sources.",
                ),
            ],
            controls=Controls(
                positive="Injected duplicates share PMID/DOI/accession and must merge.",
                negative="Known-distinct records must never merge.",
                confounders=["identifier quality varies by source"],
            ),
            analysis_plan=(
                "Build the lineage graph from stored identifiers, collapse connected "
                "components, and compare counts with the raw proxy on both corpora."
            ),
        ),
        HypothesisContract(
            contract_id="hyp_nv_causal_transportability",
            title="Transport estimators beat naive extrapolation under positivity violations",
            question=(
                "When the positivity assumption fails, does a transported effect "
                "estimate stay closer to the known truth than naive extrapolation?"
            ),
            rationale=(
                "Extrapolating a source-population effect to a target population is "
                "only valid under overlap. A synthetic study with known ground truth "
                "can show where naive extrapolation breaks and whether diagnostics "
                "catch it before the estimate is trusted."
            ),
            data_sources=[
                "synthetic source and target populations with a known effect",
                "one well-posed scenario and one with deliberately violated positivity",
            ],
            predictions=[
                Prediction(
                    statement="In the broken scenario the transported estimate is at least 50% less biased",
                    metric="transport_bias_ratio",
                    direction="at_most",
                    threshold=0.5,
                ),
                Prediction(
                    statement="Both estimators are near-unbiased in the well-posed scenario",
                    metric="max_bias_well_posed",
                    direction="at_most",
                    threshold=0.1,
                ),
                Prediction(
                    statement="The positivity diagnostic flags exactly the broken scenario",
                    metric="positivity_diagnostic_correct",
                    direction="at_least",
                    threshold=1.0,
                ),
            ],
            baseline=Baseline(
                name="naive extrapolation",
                description="Apply the source-population effect to the target population.",
            ),
            metrics=[
                MetricSpec(
                    name="transport_bias_ratio",
                    definition="|bias transport| / |bias naive| in the broken scenario.",
                ),
                MetricSpec(
                    name="max_bias_well_posed",
                    definition="max(|bias naive|, |bias transport|) when positivity holds.",
                ),
                MetricSpec(
                    name="positivity_diagnostic_correct",
                    definition="1 when the flag matches the scenario, else 0.",
                ),
            ],
            controls=Controls(
                positive="The well-posed scenario keeps both estimators close to truth.",
                negative="The broken scenario must be flagged by the diagnostic.",
                confounders=[
                    "estimator choice affects the ratio",
                    "synthetic truth is not a biological guarantee",
                ],
            ),
            analysis_plan=(
                "Simulate both scenarios with a fixed seed, estimate the transported effect, "
                "compare to the known truth, and run the positivity diagnostic."
            ),
        ),
        HypothesisContract(
            contract_id="hyp_nv_evidence_calibration",
            title="Evidence-quality heuristics are calibrated on known-design cases",
            question=(
                "How overconfident is the existing evidence-quality heuristic on cases "
                "whose study design is known from public metadata?"
            ),
            rationale=(
                "Quality scores drive ranking and gap severity. If the heuristic assigns "
                "high scores to weak designs, downstream claims inherit that optimism."
            ),
            data_sources=[
                "evidence records with design labels from source metadata "
                "(FDA label, phase 3 RCT, observational cohort, preprint, case report)",
                "adjudicated quality scores fixed before scoring",
            ],
            predictions=[
                Prediction(
                    statement="At most 25% of cases are overconfident by more than 0.2",
                    metric="overconfidence_fraction",
                    direction="at_most",
                    threshold=0.25,
                ),
                Prediction(
                    statement="The heuristic discriminates strong from weak designs (AUC >= 0.70)",
                    metric="discrimination_auc",
                    direction="at_least",
                    threshold=0.70,
                ),
            ],
            baseline=Baseline(
                name="unknown-preserving baseline",
                description="Every record scored tier 3 at 0.6 regardless of design.",
            ),
            metrics=[
                MetricSpec(
                    name="overconfidence_fraction",
                    definition="Fraction scored > adjudicated + 0.2.",
                ),
                MetricSpec(
                    name="discrimination_auc", definition="AUC separating strong from weak designs."
                ),
                MetricSpec(
                    name="mean_absolute_calibration_error", definition="Mean |score - adjudicated|."
                ),
            ],
            controls=Controls(
                positive="A regulatory label or phase 3 RCT must outrank a preprint or case report.",
                negative="Unknown-design records must not be scored as if they were strong.",
                confounders=[
                    "adjudicated scores are judgement calls",
                    "metadata design labels can be incomplete",
                ],
            ),
            analysis_plan=(
                "Assemble the labeled benchmark, score every case with the existing "
                "heuristic, and compute overconfidence, discrimination and calibration error."
            ),
        ),
    ]


def main() -> int:
    for contract in _contracts():
        try:
            path = pre_register(contract, DEFAULT_OUTPUT_DIR)
            print(f"registered {contract.contract_id} -> {path.name}")
        except FileExistsError as exc:
            print(f"already registered: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
