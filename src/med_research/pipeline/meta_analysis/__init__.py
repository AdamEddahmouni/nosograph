"""Meta-analysis and evidence synthesis for disease research.

Public entry points:

* :func:`prepare_studies`, :func:`summarize_studies` - validate and describe
  study-level effects.
* :func:`effect_from_2x2`, :func:`effect_from_continuous`,
  :func:`effect_from_correlation`, :func:`effect_from_proportion` - build
  comparable effect sizes from raw outcome data.
* :func:`fixed_effect`, :func:`random_effects`, :func:`heterogeneity` -
  pooling and between-study heterogeneity.
* :func:`estimate_tau2` - DerSimonian-Laird, Paule-Mandel, ML and REML
  between-study variance estimators.
* :func:`prediction_interval` - interval for a future study's effect.
* :func:`leave_one_out`, :func:`influence_diagnostics` - sensitivity.
* :func:`egger_test`, :func:`begg_test`, :func:`trim_and_fill`,
  :func:`pet_peese`, :func:`fail_safe_n` - publication bias.
* :func:`subgroup_analysis`, :func:`meta_regression` - moderators.
* :func:`run_meta_analysis` - orchestrated JSON report.
"""

from med_research.pipeline.meta_analysis.bias import (
    BeggResult,
    EggerResult,
    PetPeeseResult,
    TrimFillResult,
    begg_test,
    egger_test,
    fail_safe_n,
    pet_peese,
    trim_and_fill,
)
from med_research.pipeline.meta_analysis.data import (
    StudyEffect,
    prepare_studies,
    summarize_studies,
    to_records,
)
from med_research.pipeline.meta_analysis.effects import (
    EffectEstimate,
    back_transform,
    effect_from_2x2,
    effect_from_continuous,
    effect_from_correlation,
    effect_from_proportion,
)
from med_research.pipeline.meta_analysis.engine import (
    MetaAnalysisReport,
    run_meta_analysis,
)
from med_research.pipeline.meta_analysis.estimators import (
    HeterogeneityResult,
    MetaEstimate,
    Tau2Method,
    estimate_tau2,
    fixed_effect,
    heterogeneity,
    prediction_interval,
    random_effects,
    tau2_dersimonian_laird,
    tau2_ml,
    tau2_paule_mandel,
    tau2_reml,
)
from med_research.pipeline.meta_analysis.moderators import (
    MetaRegressionResult,
    RegressionCoefficient,
    meta_regression,
    subgroup_analysis,
)
from med_research.pipeline.meta_analysis.report import render_markdown, write_markdown
from med_research.pipeline.meta_analysis.sensitivity import (
    InfluenceEntry,
    LeaveOneOutEntry,
    influence_diagnostics,
    leave_one_out,
)

__all__ = [
    "BeggResult",
    "EffectEstimate",
    "EggerResult",
    "HeterogeneityResult",
    "InfluenceEntry",
    "LeaveOneOutEntry",
    "MetaAnalysisReport",
    "MetaEstimate",
    "MetaRegressionResult",
    "PetPeeseResult",
    "RegressionCoefficient",
    "StudyEffect",
    "Tau2Method",
    "TrimFillResult",
    "back_transform",
    "begg_test",
    "effect_from_2x2",
    "effect_from_continuous",
    "effect_from_correlation",
    "effect_from_proportion",
    "egger_test",
    "estimate_tau2",
    "fail_safe_n",
    "fixed_effect",
    "heterogeneity",
    "influence_diagnostics",
    "leave_one_out",
    "meta_regression",
    "pet_peese",
    "prediction_interval",
    "prepare_studies",
    "random_effects",
    "render_markdown",
    "run_meta_analysis",
    "subgroup_analysis",
    "summarize_studies",
    "tau2_dersimonian_laird",
    "tau2_ml",
    "tau2_paule_mandel",
    "tau2_reml",
    "to_records",
    "trim_and_fill",
    "write_markdown",
]
