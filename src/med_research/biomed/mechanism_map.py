"""Cross-disease mechanism map and external hold-out evaluation.

The map starts from the curated disease modules (the project's own gene lists)
and asks a falsifiable question: *does a gene's presence in other diseases
predict associations that are held out from the target disease's module?*

Two pieces:

- :func:`build_mechanism_map` -- descriptive: shared vs disease-specific
  genes, pairwise Jaccard similarity, and a shared-gene index.
- :func:`evaluate_holdout` -- inferential: for a target disease, rank every
  candidate gene using only the *other* diseases (similarity-weighted
  sharing) and score the ranking against an external positive set (for
  example Open Targets associations minus the target's own module). The
  target's own gene list never contributes to its own score, and a
  permutation null quantifies what the ranking would achieve by chance.

Everything here is deterministic given its inputs and a seed; network access
belongs to the caller (see ``scripts/run_mechanism_holdout.py``).
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "HoldoutResult",
    "build_mechanism_map",
    "curated_disease_ids",
    "enrichment_factor",
    "evaluate_holdout",
    "jaccard",
    "load_gene_sets",
    "precision_at_k",
    "rank_by_frequency",
    "rank_transfer_candidates",
]


def curated_disease_ids() -> list[str]:
    """Return the curated (CI-validated) disease ids that actually exist."""
    from med_research.diseases.base import Disease
    from med_research.diseases.identifiers import CI_VALIDATED_DISEASES

    available = set(Disease.list_all())
    return sorted(d for d in CI_VALIDATED_DISEASES if d in available)


def _gene_symbols(payload: object) -> set[str]:
    """Extract uppercase gene symbols from a disease genes payload."""
    records = payload.get("genes", []) if isinstance(payload, Mapping) else payload
    symbols: set[str] = set()
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        return symbols
    for record in records:
        if not isinstance(record, Mapping):
            continue
        symbol = record.get("id") or record.get("symbol") or record.get("gene")
        if isinstance(symbol, str) and symbol.strip():
            symbols.add(symbol.strip().upper())
    return symbols


def load_gene_sets(disease_ids: Optional[Iterable[str]] = None) -> dict[str, set[str]]:
    """Load each disease module's gene symbols (uppercase) as a set."""
    from med_research.diseases.base import Disease

    ids = list(disease_ids) if disease_ids is not None else curated_disease_ids()
    gene_sets: dict[str, set[str]] = {}
    for disease_id in ids:
        gene_sets[disease_id] = _gene_symbols(Disease(disease_id).load_genes())
    return gene_sets


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    """Jaccard similarity; two empty sets are defined as 0.0 (no evidence)."""
    a, b = set(left), set(right)
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def build_mechanism_map(gene_sets: Mapping[str, set[str]]) -> dict:
    """Describe shared vs disease-specific genes across the modules.

    Returns ``{"diseases": {id: {...}}, "pairwise_similarity": [...],
    "shared_genes": {symbol: [disease ids]}}``.
    """
    diseases: dict[str, dict] = {}
    shared_index: dict[str, list[str]] = {}
    for disease_id, genes in gene_sets.items():
        shared = {
            symbol for symbol in genes if sum(symbol in other for other in gene_sets.values()) >= 2
        }
        for symbol in shared:
            shared_index.setdefault(symbol, []).append(disease_id)
        diseases[disease_id] = {
            "gene_count": len(genes),
            "shared_gene_count": len(shared),
            "specific_gene_count": len(genes - shared),
            "shared_genes": sorted(shared),
            "specific_genes": sorted(genes - shared),
        }
    pairwise: list[dict[str, Any]] = [
        {
            "left": a,
            "right": b,
            "jaccard": round(jaccard(gene_sets[a], gene_sets[b]), 4),
            "shared": len(gene_sets[a] & gene_sets[b]),
        }
        for a, b in combinations(sorted(gene_sets), 2)
    ]
    pairwise.sort(key=lambda row: (-row["jaccard"], row["left"], row["right"]))
    return {
        "diseases": diseases,
        "pairwise_similarity": pairwise,
        "shared_genes": {k: sorted(v) for k, v in sorted(shared_index.items())},
    }


def _disease_weights(target: str, gene_sets: Mapping[str, set[str]]) -> dict[str, float]:
    """Similarity of every other disease to the target (the target is 0)."""
    return {
        disease_id: jaccard(gene_sets[target], genes)
        for disease_id, genes in gene_sets.items()
        if disease_id != target
    }


def rank_transfer_candidates(
    target: str, gene_sets: Mapping[str, set[str]]
) -> list[tuple[str, float]]:
    """Rank candidate genes by similarity-weighted evidence from other diseases.

    A gene scores the sum of Jaccard similarities of the diseases that contain
    it. The target's own genes are excluded from the candidates, so nothing
    from the target's module can leak into its own ranking.
    """
    seeds = gene_sets.get(target, set())
    weights = _disease_weights(target, gene_sets)
    scores: dict[str, float] = {}
    for disease_id, weight in weights.items():
        if weight <= 0:
            continue
        for symbol in gene_sets[disease_id] - seeds:
            scores[symbol] = scores.get(symbol, 0.0) + weight
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def rank_by_frequency(target: str, gene_sets: Mapping[str, set[str]]) -> list[tuple[str, float]]:
    """Baseline ranking: how many other diseases contain the gene (unweighted)."""
    seeds = gene_sets.get(target, set())
    counts: dict[str, float] = {}
    for disease_id, genes in gene_sets.items():
        if disease_id == target:
            continue
        for symbol in genes - seeds:
            counts[symbol] = counts.get(symbol, 0.0) + 1.0
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def precision_at_k(ranking: Sequence[tuple[str, float]], positives: Iterable[str], k: int) -> float:
    """Fraction of the top ``k`` ranked genes that are in ``positives``."""
    if k <= 0:
        raise ValueError("k must be positive")
    top = [gene for gene, _ in ranking[:k]]
    if not top:
        return 0.0
    positive_set = set(positives)
    return sum(gene in positive_set for gene in top) / len(top)


def enrichment_factor(
    precision: float, positives: Iterable[str], candidates: Iterable[str]
) -> float:
    """Precision divided by the base rate among candidates (1.0 = no enrichment)."""
    candidate_set, positive_set = set(candidates), set(positives)
    if not candidate_set:
        return 0.0
    base_rate = len(candidate_set & positive_set) / len(candidate_set)
    if base_rate <= 0:
        return 0.0
    return precision / base_rate


@dataclass(frozen=True)
class HoldoutResult:
    """One target disease's hold-out evaluation."""

    disease_id: str
    k: int
    candidates: int
    positives: int
    precision_at_k: float
    baseline_precision_at_k: float
    expected_precision: float
    enrichment_factor: float
    null_p_value: float
    null_p95: float

    def to_dict(self) -> dict:
        return asdict(self)


def _permuted_precision(
    target: str,
    gene_sets: Mapping[str, set[str]],
    positives: set[str],
    k: int,
    rng: random.Random,
) -> float:
    """Precision@k after shuffling every other disease's gene labels."""
    universe = sorted({gene for genes in gene_sets.values() for gene in genes})
    shuffled: dict[str, set[str]] = {}
    for disease_id, genes in gene_sets.items():
        if disease_id == target:
            shuffled[disease_id] = genes
        else:
            shuffled[disease_id] = set(rng.sample(universe, len(genes)))
    ranking = rank_transfer_candidates(target, shuffled)
    return precision_at_k(ranking, positives, k)


def evaluate_holdout(
    target: str,
    gene_sets: Mapping[str, set[str]],
    positives: Iterable[str],
    *,
    k: int = 10,
    n_permutations: int = 200,
    seed: int = 0,
) -> HoldoutResult:
    """Evaluate cross-disease transfer for one target against external positives.

    ``positives`` should be associations *held out* from the target module
    (e.g. Open Targets symbols minus the module's own genes). The permutation
    null resamples the other diseases' gene sets from the module universe,
    preserving their sizes, so it measures whether the observed precision is
    better than chance given the same amount of data.
    """
    if n_permutations < 1:
        raise ValueError("n_permutations must be at least 1")
    positive_set = {p.upper() for p in positives}
    ranking = rank_transfer_candidates(target, gene_sets)
    baseline = rank_by_frequency(target, gene_sets)
    candidates = [gene for gene, _ in ranking]
    effective_k = min(k, len(candidates))
    if effective_k <= 0:
        raise ValueError(f"no candidate genes for target {target!r}")

    observed = precision_at_k(ranking, positive_set, effective_k)
    baseline_precision = precision_at_k(baseline, positive_set, effective_k)
    expected = len(set(candidates) & positive_set) / len(candidates) if candidates else 0.0

    rng = random.Random(seed)
    null = [
        _permuted_precision(target, gene_sets, positive_set, effective_k, rng)
        for _ in range(n_permutations)
    ]
    null_sorted = sorted(null)
    hits = sum(value >= observed for value in null)
    p_value = (1 + hits) / (1 + n_permutations)
    p95 = null_sorted[min(len(null_sorted) - 1, int(0.95 * len(null_sorted)))]

    return HoldoutResult(
        disease_id=target,
        k=effective_k,
        candidates=len(candidates),
        positives=len(positive_set),
        precision_at_k=round(observed, 4),
        baseline_precision_at_k=round(baseline_precision, 4),
        expected_precision=round(expected, 4),
        enrichment_factor=round(enrichment_factor(observed, positive_set, candidates), 4),
        null_p_value=round(p_value, 4),
        null_p95=round(p95, 4),
    )
