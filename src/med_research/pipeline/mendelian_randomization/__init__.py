"""Mendelian randomization for causal inference from GWAS summary statistics.

Public entry points:

* :func:`harmonize_snps` - align effect alleles across exposure/outcome data.
* :func:`ivw`, :func:`mr_egger`, :func:`weighted_median` - MR estimators.
* :func:`run_mendelian_randomization` - harmonize and run every estimator.
"""

from med_research.pipeline.mendelian_randomization.engine import (
    InstrumentStrength,
    MREstimate,
    MRResult,
    instrument_strength,
    ivw,
    leave_one_out,
    mr_egger,
    run_mendelian_randomization,
    wald_ratios,
    weighted_median,
)
from med_research.pipeline.mendelian_randomization.harmonize import (
    HarmonizationResult,
    HarmonizedSNP,
    PalindromicPolicy,
    harmonize_snps,
    is_palindromic,
)

__all__ = [
    "HarmonizationResult",
    "HarmonizedSNP",
    "InstrumentStrength",
    "MREstimate",
    "MRResult",
    "PalindromicPolicy",
    "harmonize_snps",
    "instrument_strength",
    "is_palindromic",
    "ivw",
    "leave_one_out",
    "mr_egger",
    "run_mendelian_randomization",
    "wald_ratios",
    "weighted_median",
]
