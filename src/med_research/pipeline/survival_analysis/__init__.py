"""Survival analysis for time-to-event disease research data.

Public entry points:

* :func:`prepare_survival_data` - validate flat records into a dataset.
* :func:`kaplan_meier`, :func:`rmst_difference` - non-parametric curves and RMST.
* :func:`logrank_test`, :func:`pairwise_logrank` - group comparisons.
* :func:`required_events`, :func:`logrank_power` - study design.
* :func:`cox_ph`, :func:`proportional_hazards_test` - regression and diagnostics.
* :func:`run_survival_analysis` - orchestrated JSON report.
"""

from med_research.pipeline.survival_analysis.cox import (
    BaselinePoint,
    CoxCoefficient,
    CoxFit,
    CoxTest,
    PHTestResult,
    concordance_index,
    cox_ph,
    predict_survival,
    proportional_hazards_test,
    schoenfeld_residuals,
)
from med_research.pipeline.survival_analysis.data import (
    SurvivalDataset,
    SurvivalSubject,
    prepare_survival_data,
    summarize_survival_data,
    validate_survival_arrays,
)
from med_research.pipeline.survival_analysis.engine import (
    SurvivalReport,
    run_survival_analysis,
)
from med_research.pipeline.survival_analysis.kaplan_meier import (
    KaplanMeierResult,
    KMPoint,
    RMSTDifference,
    RMSTEstimate,
    at_risk_table,
    kaplan_meier,
    number_at_risk,
    rmst_difference,
    survival_at,
)
from med_research.pipeline.survival_analysis.logrank import (
    LogRankResult,
    PairwiseLogRank,
    WeightKind,
    benjamini_hochberg,
    logrank_power,
    logrank_test,
    pairwise_logrank,
    required_events,
    required_sample_size,
)
from med_research.pipeline.survival_analysis.report import render_markdown

__all__ = [
    "BaselinePoint",
    "CoxCoefficient",
    "CoxFit",
    "CoxTest",
    "KMPoint",
    "KaplanMeierResult",
    "LogRankResult",
    "PHTestResult",
    "PairwiseLogRank",
    "RMSTDifference",
    "RMSTEstimate",
    "SurvivalDataset",
    "SurvivalReport",
    "SurvivalSubject",
    "WeightKind",
    "at_risk_table",
    "benjamini_hochberg",
    "concordance_index",
    "cox_ph",
    "kaplan_meier",
    "logrank_power",
    "logrank_test",
    "number_at_risk",
    "pairwise_logrank",
    "predict_survival",
    "prepare_survival_data",
    "proportional_hazards_test",
    "render_markdown",
    "required_events",
    "required_sample_size",
    "rmst_difference",
    "run_survival_analysis",
    "schoenfeld_residuals",
    "summarize_survival_data",
    "survival_at",
    "validate_survival_arrays",
]
