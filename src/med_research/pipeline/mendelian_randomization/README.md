# Mendelian randomization (`pipeline/mendelian_randomization`)

Two-sample Mendelian randomization (MR) uses genetic variants as instrumental
variables to estimate the causal effect of an exposure on an outcome from
GWAS summary statistics. This package implements the standard estimator
toolkit with no network access and no optional heavy dependencies.

## Input table

One row per SNP:

| column | meaning |
|--------|---------|
| `snp` | variant identifier |
| `beta_exposure`, `se_exposure` | exposure effect size and standard error |
| `beta_outcome`, `se_outcome` | outcome effect size and standard error |
| `ea_exposure`, `oa_exposure` | exposure effect / other allele |
| `ea_outcome`, `oa_outcome` | outcome effect / other allele |
| `eaf_exposure`, `eaf_outcome` | optional effect-allele frequencies (palindromic SNPs) |

`load_summary_stats()` reads CSV, TSV or JSON.

## Methods

- **Harmonization** (`harmonize_snps`): direct, swapped, complementary-strand
  and complemented-swapped allele matching, with a palindromic policy
  (`drop_ambiguous` by default; MAF 0.42–0.58 is treated as ambiguous).
  Exposure effects are oriented positive by default so the MR-Egger
  intercept is interpretable.
- **Wald ratio** (`wald_ratios`): `by / bx` with delta-method variance
  `sy²/bx² + by²·sx²/bx⁴`.
- **IVW** (`ivw`): fixed-effect estimate with delta-method (default),
  first-order or second-order weights, Cochran's Q, I², and the
  multiplicative random-effects standard error
  `se·sqrt(max(1, Q/(n−1)))`.
- **MR-Egger** (`mr_egger`): weighted regression with an intercept test for
  directional pleiotropy; overdispersed standard errors are scaled by the
  residual standard error when it exceeds 1.
- **Weighted median** (`weighted_median`): weighted 50% quantile of the ratio
  estimates with parametric-bootstrap standard errors (seeded, reproducible).
- **Instrument strength** (`instrument_strength`): per-SNP first-stage
  `F = (bx/sx)²`, mean/median/minimum F, and the mean-F < 10 warning.
- **Leave-one-out** (`leave_one_out`): re-estimates after dropping each SNP
  and flags influential instruments.
- **Orchestration** (`run_mendelian_randomization`): harmonizes and runs every
  requested method, returning a deterministic JSON-serializable report with
  heterogeneity, sensitivity and a plain-language summary.

## Assumptions and limitations

MR estimates are causal only if the instrumental-variable assumptions hold:
relevance, independence (no instrument–outcome confounding) and the
exclusion restriction (no horizontal pleiotropy). MR-Egger relaxes the
exclusion restriction under the InSIDE assumption; the weighted median is
consistent when more than half of the weight comes from valid instruments.
Results are research hypotheses, not clinical conclusions.

## Usage

```python
from med_research.pipeline.mendelian_randomization import run_mendelian_randomization
from med_research.pipeline.mendelian_randomization.io import load_summary_stats

records = load_summary_stats("summary_stats.csv")
report = run_mendelian_randomization(records, nboot=1000, seed=0)
print(report["summary"]["estimate"], report["summary"]["pval"])
```

```bash
python -m med_research.pipeline.mendelian_randomization \
    --input summary_stats.csv --output mr_report.json
```
