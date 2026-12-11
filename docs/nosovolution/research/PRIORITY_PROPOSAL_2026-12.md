# Priority proposal from the NosoVolution Rev5 program

> **Status: proposed, contracts pre-registered, nothing executed yet.**
> This selects three of the four Rev5 "scientific lighthouses" that are
> executable with today's code. It does not ship results, and a planning
> document is not evidence of anything scientific.

Source: [MASTER_PROGRAM_REV5.md](MASTER_PROGRAM_REV5.md) (lighthouses at
"Four initial scientific lighthouses", execution gates at "Practical execution
priority").

## Why these three

| Lighthouse | Executable today? | Why |
|---|---|---|
| 1. Scientific evidence calibration | yes, bounded | `biomed/evidence_quality.py` and the workspace quality tiers already exist; a known-design benchmark can be labeled from public metadata |
| 2. Published model reproduction | no | needs SBML/SED-ML tooling and BioModels artifacts that are not installed |
| 3. Evidence independence | yes | source ids, PMIDs, VCV ids and study accessions are already stored per evidence record |
| 4. Causal transportability | yes | pure simulation with known ground truth; numpy/scipy are installed |

## NV-1 Evidence independence (lighthouse 3)

- **Question:** does a study-lineage graph collapse duplicate evidence records
  that the current `independent_source_count` (distinct `source_record_id`)
  double-counts?
- **Data:** a synthetic corpus with injected duplicates (same PMID/DOI/trial
  accession under different record ids) plus known-distinct records, and the
  real imported multi-source store as a descriptive read-out.
- **Baseline:** the engine's current independent-source count.
- **Controls:** every injected duplicate pair must collapse; no known-distinct
  pair may merge.
- **Metrics:** `duplicate_collapse_rate`, `false_merge_rate`,
  `lineage_reduction_fraction`.
- **Predictions:** duplicate collapse >= 0.90; false merge rate = 0.
- **Why it matters:** the gap engine's replication and contradiction counts
  inherit this limitation today.

## NV-2 Causal transportability (lighthouse 4)

- **Question:** when positivity fails, does a transported estimate stay closer
  to the known truth than naive extrapolation?
- **Data:** synthetic source and target populations with a known effect; one
  well-posed scenario and one with a deliberately violated positivity
  assumption.
- **Baseline:** naive extrapolation (apply the source effect to the target).
- **Controls:** in the well-posed scenario both estimators must be near zero
  bias; the positivity diagnostic must flag only the broken scenario.
- **Metrics:** `abs_bias_naive`, `abs_bias_transport`, `positivity_flag`.
- **Predictions:** in the broken scenario |bias_transport| <= 0.5 x
  |bias_naive|; in the well-posed scenario both biases < 0.1; the diagnostic
  flags the broken scenario and not the well-posed one.

## NV-3 Evidence calibration (lighthouse 1, bounded)

- **Question:** how overconfident is the existing evidence-quality heuristic on
  cases whose study design is known from public metadata?
- **Data:** a benchmark of evidence records with design labels derived from
  source metadata (FDA label, phase 3 RCT, observational cohort, preprint,
  case report), adjudicated quality scores fixed in advance.
- **Baseline:** a conservative unknown-preserving baseline (every record is
  "unknown", tier 3, score 0.6).
- **Controls:** a regulatory label or phase 3 RCT must score above a preprint
  or case report.
- **Metrics:** `overconfidence_fraction` (score above adjudicated by > 0.2),
  `discrimination_auc`, `mean_absolute_calibration_error`.
- **Predictions:** overconfidence fraction <= 0.25; discrimination AUC >= 0.70.

## Pre-registration

The three contracts are registered under
`data/reports/research/contracts/` (ids `hyp_nv_evidence_independence`,
`hyp_nv_causal_transportability`, `hyp_nv_evidence_calibration`) before any
data is run, via `scripts/register_nosovolution_priorities.py`. Each carries
its question, predictions, metrics, baseline and controls; a later execution
appends a claim to the claims ledger and cannot edit the contract.
