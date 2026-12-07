"""Allele harmonization for two-sample Mendelian randomization.

GWAS summary statistics report each effect size relative to an *effect
allele*. Before exposure and outcome datasets can be combined, every SNP has
to be aligned so that both effect sizes refer to the same allele on the same
strand. This module implements the standard matching rules:

* direct match (same effect/other alleles),
* swapped effect allele (flip the outcome sign),
* complementary strand (no sign change) or complemented + swapped (flip),
* palindromic (A/T or C/G) ambiguity handling driven by allele frequency,
* duplicate, invalid and zero-exposure records.

After alignment the exposure effect is optionally oriented to be positive.
Orientation does not change the inverse-variance weighted estimate but makes
the MR-Egger intercept interpretable as the average directional pleiotropic
effect (the standard convention in MR software).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from typing_extensions import TypedDict

PalindromicPolicy = Literal["drop_ambiguous", "drop_all", "keep"]

_COMPLEMENT = {"A": "T", "T": "A", "C": "G", "G": "C"}


class HarmonizedSNP(TypedDict):
    """One SNP after allele alignment."""

    snp: str
    beta_exposure: float
    se_exposure: float
    beta_outcome: float
    se_outcome: float
    eaf: float | None
    palindromic: bool


class DroppedSNP(TypedDict):
    """One discarded SNP and the reason it could not be harmonized."""

    snp: str
    reason: str


class HarmonizationResult(TypedDict):
    """Harmonized SNPs plus a full accounting of every dropped record."""

    snps: list[HarmonizedSNP]
    n_input: int
    n_harmonized: int
    n_dropped: int
    n_duplicates: int
    n_effect_allele_flips: int
    n_strand_flips: int
    n_oriented: int
    n_palindromic_kept: int
    drop_counts: dict[str, int]
    dropped: list[DroppedSNP]


def _as_float(value: Any) -> float | None:
    """Parse a finite float, rejecting booleans, blanks and non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _clean_alleles(effect: Any, other: Any) -> tuple[str, str] | None:
    """Return an upper-case single-base allele pair, or ``None`` when invalid."""
    if not isinstance(effect, str) or not isinstance(other, str):
        return None
    effect_allele = effect.strip().upper()
    other_allele = other.strip().upper()
    if len(effect_allele) != 1 or len(other_allele) != 1:
        return None
    if effect_allele == other_allele:
        return None
    if effect_allele not in _COMPLEMENT or other_allele not in _COMPLEMENT:
        return None
    return effect_allele, other_allele


def is_palindromic(effect_allele: str, other_allele: str) -> bool:
    """Return whether an allele pair is strand-ambiguous (A/T or C/G)."""
    return {effect_allele.upper(), other_allele.upper()} in ({"A", "T"}, {"C", "G"})


def _resolve_palindromic(
    record: Mapping[str, Any],
    policy: PalindromicPolicy,
) -> tuple[bool, str | None]:
    """Return ``(flip, drop_reason)`` for a palindromic SNP pair.

    ``flip`` is only meaningful when ``drop_reason`` is ``None``. Allele
    frequencies are required to resolve the strand under the default
    ``drop_ambiguous`` policy: MAF in the 0.42-0.58 band is treated as
    ambiguous and dropped, otherwise disagreement about which allele is major
    implies the outcome is reported on the opposite strand.
    """
    if policy == "drop_all":
        return False, "palindromic"
    if policy == "keep":
        return False, None

    eaf_exposure = _as_float(record.get("eaf_exposure"))
    eaf_outcome = _as_float(record.get("eaf_outcome"))
    if eaf_exposure is None or eaf_outcome is None:
        return False, "palindromic_ambiguous"
    if not (0.0 <= eaf_exposure <= 1.0 and 0.0 <= eaf_outcome <= 1.0):
        return False, "invalid_values"

    maf_exposure = min(eaf_exposure, 1.0 - eaf_exposure)
    maf_outcome = min(eaf_outcome, 1.0 - eaf_outcome)
    if 0.42 <= maf_exposure <= 0.58 or 0.42 <= maf_outcome <= 0.58:
        return False, "palindromic_ambiguous"
    return (eaf_exposure > 0.5) != (eaf_outcome > 0.5), None


def harmonize_snps(
    records: Sequence[Mapping[str, Any]],
    *,
    palindromic: PalindromicPolicy = "drop_ambiguous",
    orient_exposure: bool = True,
) -> HarmonizationResult:
    """Align exposure/outcome effect alleles across a set of SNPs.

    Args:
        records: Mappings with ``snp``, ``beta_exposure``, ``se_exposure``,
            ``beta_outcome``, ``se_outcome``, ``ea_exposure``, ``oa_exposure``,
            ``ea_outcome`` and ``oa_outcome``.``eaf_exposure``/``eaf_outcome``
            are optional and only used to resolve palindromic SNPs.
        palindromic: How to treat A/T and C/G SNPs whose strand cannot be
            determined: ``drop_ambiguous`` (default; use allele frequency and
            drop MAF 0.42-0.58), ``drop_all`` or ``keep``.
        orient_exposure: Flip both effect signs when the exposure effect is
            negative so every instrument has a positive exposure effect.

    Returns:
        Harmonized SNPs plus drop counts and flip/orientation accounting.
    """

    items = list(records)
    kept: list[HarmonizedSNP] = []
    dropped: list[DroppedSNP] = []
    drop_counts: dict[str, int] = {}
    seen: set[str] = set()
    n_duplicates = 0
    n_effect_allele_flips = 0
    n_strand_flips = 0
    n_oriented = 0
    n_palindromic_kept = 0

    def drop(snp: str, reason: str) -> None:
        dropped.append({"snp": snp, "reason": reason})
        drop_counts[reason] = drop_counts.get(reason, 0) + 1

    for index, record in enumerate(items):
        raw_snp = record.get("snp")
        snp = str(raw_snp).strip() if raw_snp is not None else ""
        if not snp:
            drop(f"row_{index}", "missing_snp")
            continue
        if snp in seen:
            n_duplicates += 1
            drop(snp, "duplicate")
            continue
        seen.add(snp)

        beta_exposure = _as_float(record.get("beta_exposure"))
        se_exposure = _as_float(record.get("se_exposure"))
        beta_outcome = _as_float(record.get("beta_outcome"))
        se_outcome = _as_float(record.get("se_outcome"))
        if (
            beta_exposure is None
            or se_exposure is None
            or beta_outcome is None
            or se_outcome is None
        ):
            drop(snp, "invalid_values")
            continue
        if se_exposure <= 0 or se_outcome <= 0:
            drop(snp, "invalid_values")
            continue
        if beta_exposure == 0:
            drop(snp, "zero_exposure")
            continue

        exposure_pair = _clean_alleles(record.get("ea_exposure"), record.get("oa_exposure"))
        outcome_pair = _clean_alleles(record.get("ea_outcome"), record.get("oa_outcome"))
        if exposure_pair is None or outcome_pair is None:
            drop(snp, "invalid_alleles")
            continue

        ea_exposure, oa_exposure = exposure_pair
        ea_outcome, oa_outcome = outcome_pair
        flip_outcome = False
        strand_flip = False
        palindromic_pair = is_palindromic(ea_exposure, oa_exposure) and is_palindromic(
            ea_outcome, oa_outcome
        )

        if palindromic_pair:
            if {ea_exposure, oa_exposure} != {ea_outcome, oa_outcome}:
                drop(snp, "incompatible_alleles")
                continue
            flip_outcome, reason = _resolve_palindromic(record, palindromic)
            if reason is not None:
                drop(snp, reason)
                continue
            n_palindromic_kept += 1
        elif ea_exposure == ea_outcome and oa_exposure == oa_outcome:
            pass
        elif ea_exposure == oa_outcome and oa_exposure == ea_outcome:
            flip_outcome = True
        elif _COMPLEMENT[ea_outcome] == ea_exposure and _COMPLEMENT[oa_outcome] == oa_exposure:
            strand_flip = True
        elif _COMPLEMENT[ea_outcome] == oa_exposure and _COMPLEMENT[oa_outcome] == ea_exposure:
            strand_flip = True
            flip_outcome = True
        else:
            drop(snp, "incompatible_alleles")
            continue

        if flip_outcome:
            beta_outcome = -beta_outcome
            n_effect_allele_flips += 1
        if strand_flip:
            n_strand_flips += 1
        if orient_exposure and beta_exposure < 0:
            beta_exposure = -beta_exposure
            beta_outcome = -beta_outcome
            n_oriented += 1

        eaf = _as_float(record.get("eaf_exposure"))
        if eaf is None:
            eaf = _as_float(record.get("eaf_outcome"))
        if eaf is not None and not 0.0 <= eaf <= 1.0:
            eaf = None

        kept.append(
            {
                "snp": snp,
                "beta_exposure": beta_exposure,
                "se_exposure": se_exposure,
                "beta_outcome": beta_outcome,
                "se_outcome": se_outcome,
                "eaf": eaf,
                "palindromic": palindromic_pair,
            }
        )

    return {
        "snps": kept,
        "n_input": len(items),
        "n_harmonized": len(kept),
        "n_dropped": len(dropped),
        "n_duplicates": n_duplicates,
        "n_effect_allele_flips": n_effect_allele_flips,
        "n_strand_flips": n_strand_flips,
        "n_oriented": n_oriented,
        "n_palindromic_kept": n_palindromic_kept,
        "drop_counts": dict(sorted(drop_counts.items())),
        "dropped": dropped,
    }
