"""GWAS x expression convergence.

Pure analysis helpers for discovery item 6 (#78): intersect a disease's
GWAS-associated genes with its curated expression-consensus genes, rank the
convergent targets, and test whether the overlap exceeds a size-matched
permutation null.

The two axes are independent evidence types: genetic association (GWAS
Catalog) and differential expression (the curated GEO consensus owned by
``pipeline.gene_expression.geo``). A gene supported by both is a stronger
candidate than one supported by either alone -- but an overlap is only
interesting if it exceeds chance, which is why every result carries a
permutation p-value and an overlap ratio against the expected count.

Network access belongs to the caller (``scripts/run_gwas_expression.py``).
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from typing import Iterable, Mapping, Optional

__all__ = [
    "ConvergenceResult",
    "evaluate_convergence",
    "expression_genes",
    "load_expression_consensus",
    "permutation_p_value",
    "rank_convergent_targets",
]


def load_expression_consensus(
    disease_ids: Optional[Iterable[str]] = None,
) -> dict[str, dict[str, dict]]:
    """Flatten the curated GEO consensus into ``{disease: {gene: entry}}``.

    Each entry keeps ``direction`` (``upregulated``/``downregulated``),
    ``fold_change`` and ``confidence``. Diseases without a curated consensus
    are returned with an empty mapping.
    """
    from med_research.pipeline.gene_expression.geo import DISEASE_CONSENSUS_GENES

    ids = list(disease_ids) if disease_ids is not None else sorted(DISEASE_CONSENSUS_GENES)
    flattened: dict[str, dict[str, dict]] = {}
    for disease_id in ids:
        consensus = DISEASE_CONSENSUS_GENES.get(disease_id) or {}
        genes: dict[str, dict] = {}
        for direction in ("upregulated", "downregulated"):
            entries = consensus.get(direction) or {}
            if not isinstance(entries, Mapping):
                continue
            for gene, entry in entries.items():
                payload = dict(entry) if isinstance(entry, Mapping) else {}
                payload["direction"] = direction
                genes[str(gene).upper()] = payload
        flattened[disease_id] = genes
    return flattened


def expression_genes(consensus: Mapping[str, Mapping[str, dict]]) -> set[str]:
    """The gene symbols in one disease's consensus."""
    return {str(gene).upper() for gene in consensus}


def rank_convergent_targets(
    gwas: Mapping[str, float],
    expression: Mapping[str, Mapping],
    *,
    top_n: Optional[int] = None,
) -> list[dict]:
    """Rank genes present in both axes.

    ``gwas`` maps gene -> best p-value. Score is
    ``-log10(p) * confidence`` so a strong genetic signal with confident
    expression evidence ranks above a weak signal. Ties break on the gene
    symbol for determinism.
    """
    targets: list[dict] = []
    for gene in sorted(set(gwas) & set(expression)):
        p_value = gwas[gene]
        try:
            p = float(p_value)
        except (TypeError, ValueError):
            p = 1.0
        p = min(max(p, 1e-300), 1.0)
        entry = expression[gene]
        confidence = float(entry.get("confidence") or 0.0)
        targets.append(
            {
                "gene": gene,
                "gwas_best_p": p,
                "expression_direction": str(entry.get("direction") or ""),
                "fold_change": entry.get("fold_change"),
                "confidence": confidence,
                "score": round(-math.log10(p) * confidence, 4),
            }
        )
    targets.sort(key=lambda item: (-item["score"], item["gene"]))
    return targets[:top_n] if top_n is not None else targets


def permutation_p_value(
    gwas: set[str],
    expression: set[str],
    universe: list[str],
    *,
    permutations: int,
    seed: int,
) -> float:
    """One-sided p-value for the observed overlap under a size-matched null.

    The null resamples ``len(expression)`` genes from ``universe`` for every
    permutation; the p-value is ``(1 + hits) / (1 + permutations)``.
    """
    if permutations < 1:
        raise ValueError("permutations must be at least 1")
    if not gwas or not expression or not universe:
        return 1.0
    observed = len(gwas & expression)
    rng = random.Random(seed)
    size = min(len(expression), len(universe))
    hits = 0
    for _ in range(permutations):
        sample = set(rng.sample(universe, size))
        if len(sample & gwas) >= observed:
            hits += 1
    return (1 + hits) / (1 + permutations)


@dataclass
class ConvergenceResult:
    """One disease's GWAS x expression convergence."""

    disease_id: str
    gwas_genes: int
    expression_genes: int
    overlap: int
    expected_overlap: float
    overlap_ratio: float
    p_value: float
    targets: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_convergence(
    gwas: Mapping[str, Mapping[str, float]],
    expression: Mapping[str, Mapping[str, dict]],
    *,
    permutations: int = 500,
    seed: int = 0,
    top_n: int = 10,
) -> dict:
    """Evaluate convergence for every disease present in both axes.

    Returns ``{"per_disease": [...], "aggregate": {...}}`` where the aggregate
    carries ``mean_overlap_ratio``, ``fraction_significant`` (p <= 0.05) and
    ``total_overlap`` across evaluated diseases.
    """
    universe = sorted(
        {str(gene).upper() for genes in gwas.values() for gene in genes}
        | {str(gene).upper() for genes in expression.values() for gene in genes}
    )
    per_disease: list[ConvergenceResult] = []
    for disease_id in sorted(set(gwas) & set(expression)):
        gwas_set = {str(gene).upper() for gene in gwas[disease_id]}
        expression_map = expression[disease_id]
        expression_set = expression_genes(expression_map)
        if not gwas_set or not expression_set:
            continue
        expected = len(gwas_set) * len(expression_set) / len(universe) if universe else 0.0
        overlap = len(gwas_set & expression_set)
        per_disease.append(
            ConvergenceResult(
                disease_id=disease_id,
                gwas_genes=len(gwas_set),
                expression_genes=len(expression_set),
                overlap=overlap,
                expected_overlap=round(expected, 3),
                overlap_ratio=round(overlap / expected, 3) if expected else 0.0,
                p_value=round(
                    permutation_p_value(
                        gwas_set,
                        expression_set,
                        universe,
                        permutations=permutations,
                        seed=seed,
                    ),
                    4,
                ),
                targets=rank_convergent_targets(gwas[disease_id], expression_map, top_n=top_n),
            )
        )

    evaluated = len(per_disease)
    aggregate = {
        "evaluated_diseases": evaluated,
        "universe_genes": len(universe),
        "mean_overlap_ratio": (
            round(sum(r.overlap_ratio for r in per_disease) / evaluated, 4) if evaluated else 0.0
        ),
        "fraction_significant": (
            round(sum(r.p_value <= 0.05 for r in per_disease) / evaluated, 4) if evaluated else 0.0
        ),
        "total_overlap": sum(r.overlap for r in per_disease),
    }
    return {"per_disease": [r.to_dict() for r in per_disease], "aggregate": aggregate}
