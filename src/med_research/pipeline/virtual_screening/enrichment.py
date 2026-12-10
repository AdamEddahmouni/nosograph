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

from typing import Iterable, Mapping, Sequence

from med_research.biomed.signature_inversion import auc, permutation_p_value

__all__ = ["enrichment_factor", "evaluate_enrichment"]

DEFAULT_FRACTIONS: tuple[float, ...] = (0.01, 0.05, 0.10)


def _ranked(scores: Mapping[str, float]) -> list[str]:
    """Compounds best-first; ties break on id for determinism.

    Enrichment factors at a cut are therefore cut-sensitive when many scores
    tie, while the AUC stays tie-aware (average ranks).
    """
    return sorted(scores, key=lambda compound: (-scores[compound], compound))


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
    top_size = max(1, round(library_size * fraction))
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
) -> dict:
    """Full enrichment summary for one ranked screening library.

    ``score_basis`` is recorded verbatim so a property-based estimate can never
    be mistaken for a docking result.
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
        "enrichment_factors": {
            f"ef_{round(f * 100)}pct": enrichment_factor(scores, active_set, f) for f in fractions
        },
        "precision_at_cutoff": round(hits_at_cutoff / len(top_cutoff), 4) if top_cutoff else 0.0,
        "cutoff": len(top_cutoff),
        "top_compounds": ranking[: max(1, cutoff)],
        "random_auc": 0.5,
    }
