"""Decoy-enrichment evaluation for virtual-screening rankings.

A screening report that only shows top docking scores cannot tell you whether
the ranking is informative. This module treats the question as a retrospective
classification problem: compounds that are known to bind the target
("actives") should rank above the rest of the screened library ("decoys").

It reports ROC-AUC, enrichment factors at fixed fractions of the ranked
library, precision at a cut-off, and a permutation p-value for the AUC, so a
result always carries both an effect size and a chance baseline.

Pure functions: the caller supplies scores and labels.
"""

from __future__ import annotations

import random
from typing import Iterable, Mapping, Sequence

from med_research.biomed.signature_inversion import auc, permutation_p_value

__all__ = [
    "DEFAULT_MIN_COMPOUNDS_FOR_EF",
    "bootstrap_auc_ci",
    "cut_size",
    "enrichment_factor",
    "evaluate_enrichment",
    "metric_power",
    "top_k_precision",
]

DEFAULT_FRACTIONS: tuple[float, ...] = (0.01, 0.05, 0.10)

#: Below this many compounds a fixed-fraction enrichment factor is decided by
#: one or two compounds and should not be a primary metric.
DEFAULT_MIN_COMPOUNDS_FOR_EF = 10


def _ranked(scores: Mapping[str, float]) -> list[str]:
    """Compounds best-first; ties break on id for determinism.

    Enrichment factors at a cut are therefore cut-sensitive when many scores
    tie, while the AUC stays tie-aware (average ranks).
    """
    return sorted(scores, key=lambda compound: (-scores[compound], compound))


def cut_size(library_size: int, fraction: float) -> int:
    """Compounds in the top ``fraction`` of a library (at least one)."""
    if not 0 < fraction <= 1:
        raise ValueError("fraction must be in (0, 1]")
    if library_size < 0:
        raise ValueError("library_size must be non-negative")
    return max(1, round(library_size * fraction))


def top_k_precision(
    scores: Mapping[str, float],
    actives: Iterable[str],
    k: int,
) -> float:
    """Fraction of the top ``k`` ranked compounds that are actives."""
    if k <= 0:
        return 0.0
    active_set = set(actives) & set(scores)
    top = _ranked(scores)[:k]
    if not top:
        return 0.0
    return round(sum(1 for compound in top if compound in active_set) / len(top), 4)


def bootstrap_auc_ci(
    scores: Mapping[str, float],
    actives: Iterable[str],
    *,
    resamples: int = 1000,
    seed: int = 0,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """Percentile bootstrap confidence interval for the AUC.

    Compounds are resampled with replacement, so the interval reflects how much
    the AUC depends on which few actives happened to be scored. Returns the
    chance value ``(0.5, 0.5)`` when one class is empty, matching :func:`auc`.
    """
    if resamples < 1:
        raise ValueError("resamples must be at least 1")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be in (0, 1)")
    ids = sorted(scores)
    active_set = set(actives) & set(scores)
    if not active_set or len(active_set) == len(ids):
        return (0.5, 0.5)
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(resamples):
        sample = [ids[rng.randrange(len(ids))] for _ in ids]
        indexed = {str(position): scores[compound] for position, compound in enumerate(sample)}
        positives = {
            str(position) for position, compound in enumerate(sample) if compound in active_set
        }
        values.append(auc(indexed, positives))
    values.sort()
    alpha = (1.0 - confidence) / 2.0
    low = values[int(alpha * (len(values) - 1))]
    high = values[int((1.0 - alpha) * (len(values) - 1))]
    return (round(low, 4), round(high, 4))


def enrichment_factor(
    scores: Mapping[str, float],
    actives: Iterable[str],
    fraction: float,
) -> float:
    """Enrichment factor at ``fraction`` of the ranked library.

    ``EF = (hits / top_size) / (total_actives / library_size)``; 1.0 means no
    enrichment, 0.0 means no actives were scored at all.
    """
    if not 0 < fraction <= 1:
        raise ValueError("fraction must be in (0, 1]")
    active_set = set(actives) & set(scores)
    library_size = len(scores)
    if not active_set or library_size == 0:
        return 0.0
    top_size = cut_size(library_size, fraction)
    top = _ranked(scores)[:top_size]
    hits = sum(1 for compound in top if compound in active_set)
    return round((hits / top_size) / (len(active_set) / library_size), 4)


def evaluate_enrichment(
    scores: Mapping[str, float],
    actives: Iterable[str],
    *,
    fractions: Sequence[float] = DEFAULT_FRACTIONS,
    cutoff: int = 10,
    permutations: int = 500,
    seed: int = 0,
    score_basis: str = "unspecified",
    min_compounds: int = DEFAULT_MIN_COMPOUNDS_FOR_EF,
    bootstrap_resamples: int = 1000,
) -> dict:
    """Full enrichment summary for one ranked screening library.

    ``score_basis`` is recorded verbatim so a property-based estimate can never
    be mistaken for a docking result. Enrichment factors whose cut holds fewer
    than ``min_compounds`` compounds are reported but flagged as underpowered in
    ``underpowered_enrichment_factors``; ``auc_ci95`` and ``top_k_precision`` are
    the variance-aware companions to the point estimates.
    """
    active_set = set(actives) & set(scores)
    ranking = _ranked(scores)
    top_cutoff = ranking[: max(1, cutoff)]
    hits_at_cutoff = sum(1 for compound in top_cutoff if compound in active_set)
    return {
        "score_basis": score_basis,
        "n_scored": len(scores),
        "n_actives": len(active_set),
        "n_decoys": len(scores) - len(active_set),
        "auc": round(auc(scores, active_set), 4),
        "auc_p_value": round(
            permutation_p_value(scores, active_set, permutations=permutations, seed=seed), 4
        ),
        "auc_ci95": list(
            bootstrap_auc_ci(scores, active_set, resamples=bootstrap_resamples, seed=seed)
        ),
        "enrichment_factors": {
            f"ef_{round(f * 100)}pct": enrichment_factor(scores, active_set, f) for f in fractions
        },
        "enrichment_cut_sizes": {
            f"ef_{round(f * 100)}pct": cut_size(len(scores), f) for f in fractions
        },
        "underpowered_enrichment_factors": [
            f"ef_{round(f * 100)}pct" for f in fractions if cut_size(len(scores), f) < min_compounds
        ],
        "top_k_precision": top_k_precision(scores, active_set, cutoff),
        "precision_at_cutoff": round(hits_at_cutoff / len(top_cutoff), 4) if top_cutoff else 0.0,
        "cutoff": len(top_cutoff),
        "top_compounds": ranking[: max(1, cutoff)],
        "random_auc": 0.5,
    }


def metric_power(
    *,
    replicates: int = 200,
    library_size: int = 250,
    actives: int = 25,
    effect: float = 0.5,
    cutoff: int = 10,
    seed: int = 0,
) -> dict:
    """Sampling variability of EF 1% versus top-k precision under a known signal.

    Decoys score ``N(0, 1)`` and actives ``N(effect, 1)`` (higher is better), so
    each replicate ranks the whole library. This measures the metrics' noise,
    not a docking result: it shows how often a fixed-fraction EF is decided by
    one or two compounds.
    """
    if replicates < 1:
        raise ValueError("replicates must be at least 1")
    if not 0 < actives < library_size:
        raise ValueError("actives must be between 1 and library_size - 1")
    rng = random.Random(seed)
    ef_values: list[float] = []
    precision_values: list[float] = []
    for _ in range(replicates):
        scores = {f"c{index}": rng.gauss(0.0, 1.0) for index in range(library_size - actives)}
        active_ids: set[str] = set()
        for index in range(actives):
            compound = f"a{index}"
            scores[compound] = rng.gauss(effect, 1.0)
            active_ids.add(compound)
        ef_values.append(enrichment_factor(scores, active_ids, 0.01))
        precision_values.append(top_k_precision(scores, active_ids, cutoff))

    def summarize(values: list[float]) -> dict[str, float]:
        mean = sum(values) / len(values)
        variance = (
            sum((value - mean) ** 2 for value in values) / (len(values) - 1)
            if len(values) > 1
            else 0.0
        )
        sd = variance**0.5
        return {
            "mean": round(mean, 4),
            "sd": round(sd, 4),
            "cv": round(sd / mean, 4) if mean else 0.0,
            "zero_fraction": round(sum(1 for value in values if value == 0.0) / len(values), 4),
        }

    base_rate = actives / library_size
    return {
        "parameters": {
            "replicates": replicates,
            "library_size": library_size,
            "actives": actives,
            "effect": effect,
            "cutoff": cutoff,
            "seed": seed,
        },
        "ef_1pct": summarize(ef_values),
        "precision_at_cutoff": summarize(precision_values),
        "baseline_precision": round(base_rate, 4),
        "detection_rate": {
            "ef_1pct": round(sum(1 for value in ef_values if value > 1.0) / replicates, 4),
            "precision_at_cutoff": round(
                sum(1 for value in precision_values if value > base_rate) / replicates, 4
            ),
        },
    }
