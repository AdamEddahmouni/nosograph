# Survival analysis (`pipeline/survival_analysis`)

Time-to-event analysis for disease research data: Kaplan-Meier curves,
log-rank comparisons and Cox proportional hazards regression, with no network
access and no optional heavy dependencies (NumPy and SciPy only).

## Input table

One row per subject:

| column | meaning |
|--------|---------|
| `time` | follow-up duration (non-negative) |
| `event` | `1`/`true` when the event was observed, `0`/`false` when censored |
| `group` | optional arm/cohort label (defaults to `all`) |
| `subject_id` | optional stable identifier |
| other numeric columns | covariates (auto-detected unless named explicitly) |

`load_survival_data()` reads CSV, TSV or JSON (`[records]` or
`{"subjects": [...]}`).

## Methods

### Kaplan-Meier (`kaplan_meier`)

- Product-limit estimate with at-risk / event / censored counts per event time.
- Greenwood standard errors and three interval transformations: complementary
  log-log (default), log and plain.
- Median and arbitrary survival quantiles.
- Restricted mean survival time (area under the curve to `tau`) with the
  Klein-Moeschberger Greenwood-type variance; `rmst_difference` compares two
  curves with a z test.
- `survival_at`, `number_at_risk` and `at_risk_table` for curve lookup.

### Log-rank family (`logrank_test`)

- k-sample Mantel-Haenszel log-rank, chi-square with `k - 1` df.
- Weights: `logrank`, `gehan` (Wilcoxon), `tarone_ware`, `peto` and
  `fleming_harrington` (`q` emphasises early differences, `p` late ones).
- Stratified testing (sum `O - E` and `V` across strata).
- `pairwise_logrank` for post-hoc two-group comparisons with
  Benjamini-Hochberg adjusted p-values.

### Study design (`required_events`, `logrank_power`, `required_sample_size`)

Schoenfeld's event-driven formulas:
`d = (z_{1-alpha/2} + z_power)^2 / (log(HR)^2 * pi * (1-pi))`, where `pi` is the
allocation fraction. For example `HR = 0.5`, two-sided `alpha = 0.05`, 80%
power and equal allocation requires 66 events.

### Cox proportional hazards (`cox_ph`)

- Newton-Raphson maximisation of the partial likelihood with Efron ties
  (Breslow optional); internally centred/scaled covariates are reported back on
  the original scale.
- Hazard ratios with Wald confidence intervals.
- Global likelihood-ratio, Wald and score tests.
- Harrell's concordance index.
- Breslow baseline cumulative hazard at the mean covariates and
  `predict_survival` for absolute survival predictions.
- `schoenfeld_residuals` for aggregated per-event-time diagnostics.
- `proportional_hazards_test`: a Wald test of covariate x time interactions
  fitted by maximum partial likelihood, per covariate and jointly.

### Orchestration (`run_survival_analysis`)

Validates records, estimates overall and per-group curves, runs the log-rank
family with pairwise comparisons, fits Cox when covariates exist, checks
proportional hazards and returns a deterministic JSON report with a
plain-language summary. `render_markdown` formats the same report for humans.

## Assumptions and limitations

- Right censoring only, with non-informative censoring assumed.
- The log-rank test is most powerful under proportional hazards; weighted
  variants target early/late differences.
- Cox hazard ratios are conditional associations under the proportional
  hazards assumption. They are not causal effects and not clinical advice.
- Small samples, sparse event counts and heavy ties make every estimator
  unstable; the engines report event counts and flag non-convergence rather
  than hiding it.
- The Cox Newton loop and the concordance index are O(n² p²) and O(n²)
  respectively; the engine targets research-scale cohorts (hundreds to a few
  thousand subjects), not millions of rows.

## Usage

```python
from med_research.pipeline.survival_analysis import run_survival_analysis
from med_research.pipeline.survival_analysis.io import load_survival_data

records = load_survival_data("subjects.csv")
report = run_survival_analysis(records, group="arm", covariates=["age", "sex"])
print(report["summary"]["notes"])
```

```bash
python -m med_research.pipeline.survival_analysis \
    --input subjects.csv --group arm --covariates age,sex \
    --tau 60 --output survival_report.json

python -m med_research.pipeline.survival_analysis \
    --input subjects.csv --format markdown --output survival_report.md
```
