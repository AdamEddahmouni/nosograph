"""HPO phenotype similarity and differential-diagnosis benchmarking.

Pure parsing and scoring helpers used by
``scripts/run_phenotype_ddx.py``. Nothing here touches the network or the
filesystem beyond reading a path the caller hands in.

The similarity is an information-content-weighted Jaccard over HPO terms
(with ancestor closure when an ontology is supplied): a term shared by many
diseases contributes little, a rare shared term contributes a lot.
"""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

__all__ = [
    "ancestor_closure",
    "apply_closure",
    "build_index",
    "evaluate_leave_one_out",
    "idf_weights",
    "merge_hpoa_by_mondo",
    "parse_hpoa",
    "parse_obo",
    "parse_obo_xrefs",
    "rank_candidates",
    "split_profile",
    "weighted_jaccard",
]


def _iter_obo_stanzas(text: Iterable[str]) -> Iterable[dict[str, list[str]]]:
    stanza: Optional[dict[str, list[str]]] = None
    for line in text:
        line = line.rstrip("\n")
        if line.startswith("["):
            if stanza is not None:
                yield stanza
            stanza = defaultdict(list)
            continue
        if stanza is None or not line or line.startswith("!"):
            continue
        key, _, value = line.partition(": ")
        stanza[key.strip()].append(value.split(" ! ", 1)[0].strip())
    if stanza is not None:
        yield stanza


def parse_obo(path: Path | str) -> dict[str, dict[str, list[str]]]:
    """Parse an OBO file into ``{stanza_id: {tag: [values]}}`` (first id wins)."""
    text = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    parsed: dict[str, dict[str, list[str]]] = {}
    for stanza in _iter_obo_stanzas(text):
        ids = stanza.get("id") or []
        if not ids:
            continue
        parsed[ids[0]] = dict(stanza)
    return parsed


def parse_obo_xrefs(path: Path | str, *, prefix_filter: Sequence[str] = ()) -> dict[str, str]:
    """Map external xrefs (``OMIM:152700``) to their primary OBO id.

    Streams the file stanza by stanza so a large ontology never has to be held
    in memory. Obsolete stanzas are skipped; when several active stanzas share
    an xref the lexicographically smallest primary id wins so the result is
    deterministic.
    """
    xref_to_primary: dict[str, str] = {}
    with Path(path).open(encoding="utf-8", errors="replace") as handle:
        for stanza in _iter_obo_stanzas(handle):
            ids = stanza.get("id") or []
            if not ids:
                continue
            primary = ids[0]
            if any(value.lower() == "true" for value in stanza.get("is_obsolete", [])):
                continue
            for xref in stanza.get("xref", []):
                token = xref.split(" ", 1)[0].strip()
                if not token or ":" not in token:
                    continue
                if prefix_filter and token.split(":", 1)[0].upper() not in prefix_filter:
                    continue
                existing = xref_to_primary.get(token)
                if existing is None or primary < existing:
                    xref_to_primary[token] = primary
    return xref_to_primary


def parse_hpoa(path: Path | str) -> dict[str, dict[str, object]]:
    """Parse ``phenotype.hpoa`` into ``{disease_id: {"name", "terms"}}``.

    Rows with an empty phenotype id are skipped; ``qualifier == NOT`` rows are
    excluded from the positive phenotype set (they assert absence).
    """
    profiles: dict[str, dict[str, object]] = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) < 5 or ":" not in fields[0]:
            continue
        disease_id, disease_name, qualifier, hpo_id = (
            fields[0].strip(),
            fields[1].strip(),
            fields[2].strip().upper(),
            fields[3].strip(),
        )
        if not hpo_id.startswith("HP:"):
            continue
        entry = profiles.setdefault(disease_id, {"name": disease_name, "terms": set()})
        if qualifier != "NOT":
            terms = entry["terms"]
            assert isinstance(terms, set)
            terms.add(hpo_id)
    return profiles


def merge_hpoa_by_mondo(
    hpoa: Mapping[str, Mapping[str, object]],
    xref_to_mondo: Mapping[str, str],
) -> dict[str, set[str]]:
    """Merge HPOA disease rows into MONDO-keyed phenotype sets (unmapped rows dropped)."""
    merged: dict[str, set[str]] = {}
    for disease_id, entry in hpoa.items():
        mondo = xref_to_mondo.get(disease_id)
        if mondo is None:
            continue
        terms = entry.get("terms") or set()
        if not isinstance(terms, set) or not terms:
            continue
        merged.setdefault(mondo, set()).update(terms)
    return merged


def ancestor_closure(ontology: Mapping[str, Mapping[str, list[str]]]) -> dict[str, frozenset[str]]:
    """Return ``{term: {term and all is_a ancestors}}`` with cycle-safe memoization."""
    parents = {
        term: [p for p in stanza.get("is_a", []) if p in ontology]
        for term, stanza in ontology.items()
    }
    closure: dict[str, frozenset[str]] = {}

    def visit(term: str) -> frozenset[str]:
        if term in closure:
            return closure[term]
        accumulator: set[str] = {term}
        stack = list(parents.get(term, []))
        seen: set[str] = set()
        while stack:
            parent = stack.pop()
            if parent in seen:
                continue
            seen.add(parent)
            accumulator.add(parent)
            stack.extend(parents.get(parent, []))
        result = frozenset(accumulator)
        closure[term] = result
        return result

    for term in ontology:
        visit(term)
    return closure


def apply_closure(
    profiles: Mapping[str, Iterable[str]], closure: Mapping[str, frozenset[str]]
) -> dict[str, frozenset[str]]:
    """Expand each profile with ancestors; unknown terms are kept as-is."""
    expanded: dict[str, frozenset[str]] = {}
    for key, terms in profiles.items():
        result: set[str] = set()
        for term in terms:
            result.update(closure.get(term, frozenset({term})))
        expanded[key] = frozenset(result)
    return expanded


def idf_weights(profiles: Mapping[str, Iterable[str]]) -> dict[str, float]:
    """Inverse document frequency per term over a collection of profiles."""
    total = len(profiles)
    df: dict[str, int] = defaultdict(int)
    for terms in profiles.values():
        for term in set(terms):
            df[term] += 1
    return {term: math.log((total + 1) / (count + 1)) + 1.0 for term, count in df.items()}


def build_index(profiles: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Inverted index ``term -> [profile ids]`` for efficient ranking."""
    index: dict[str, list[str]] = defaultdict(list)
    for key in sorted(profiles):
        for term in set(profiles[key]):
            index[term].append(key)
    return dict(index)


def weighted_jaccard(
    left: Iterable[str], right: Iterable[str], weights: Mapping[str, float]
) -> float:
    """Information-content-weighted Jaccard similarity of two term sets."""
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    shared = sum(weights.get(term, 1.0) for term in a & b)
    union = sum(weights.get(term, 1.0) for term in a | b)
    return shared / union if union else 0.0


def rank_candidates(
    case: Iterable[str],
    candidates: Mapping[str, Iterable[str]],
    weights: Mapping[str, float],
    index: Optional[Mapping[str, list[str]]] = None,
    totals: Optional[Mapping[str, float]] = None,
) -> list[tuple[str, float]]:
    """Rank candidate profiles by weighted Jaccard against ``case``.

    Only candidates sharing at least one weighted term with the case can score
    above zero, so an inverted index keeps this linear in shared-term postings
    rather than quadratic in the number of candidates. ``totals`` may carry
    precomputed per-candidate weight sums (the caller is responsible for keeping
    them in step with ``candidates``).
    """
    case_set = set(case)
    if index is None:
        index = build_index(candidates)
    shared: dict[str, float] = defaultdict(float)
    for term in case_set:
        weight = weights.get(term, 1.0)
        for candidate in index.get(term, ()):
            shared[candidate] += weight
    case_total = sum(weights.get(term, 1.0) for term in case_set)
    if totals is None:
        totals = {
            candidate: sum(weights.get(term, 1.0) for term in set(terms))
            for candidate, terms in candidates.items()
        }
    scored: list[tuple[str, float]] = []
    for candidate, intersection in shared.items():
        union = case_total + totals.get(candidate, 0.0) - intersection
        if union > 0:
            scored.append((candidate, intersection / union))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored


def split_profile(terms: Iterable[str], *, seed: int) -> tuple[frozenset[str], frozenset[str]]:
    """Deterministically split a term set into a case half and a remaining half."""
    import random

    ordered = sorted(terms)
    random.Random(seed).shuffle(ordered)
    midpoint = max(1, len(ordered) // 2)
    return frozenset(ordered[:midpoint]), frozenset(ordered[midpoint:])


def evaluate_leave_one_out(
    raw_profiles: Mapping[str, frozenset[str]],
    *,
    closure: Optional[Mapping[str, frozenset[str]]] = None,
    seed: int = 0,
    min_terms: int = 10,
    max_evaluated: int = 400,
    hold_out_case: bool = True,
) -> dict[str, object]:
    """Half-profile differential diagnosis over MONDO-merged disease profiles.

    ``raw_profiles`` are the un-closed phenotype sets. For every eligible
    disease (up to ``max_evaluated``, in deterministic order), half of its raw
    terms form the case and the case is closed *after* splitting so shared
    ancestors cannot leak into both halves.

    With ``hold_out_case=True`` (the strict protocol) the other half stays in
    the true disease's candidate profile and the true disease is rescored
    without its case terms. With ``hold_out_case=False`` (the standard
    differential-diagnosis protocol) every candidate keeps its full profile,
    which mirrors a real patient whose disease entry already exists in the
    database.
    """
    eligible = sorted(key for key, terms in raw_profiles.items() if len(terms) >= min_terms)
    if len(eligible) > max_evaluated:
        stride = len(eligible) / max_evaluated
        eligible = [eligible[int(i * stride)] for i in range(max_evaluated)]

    def close(terms: Iterable[str]) -> frozenset[str]:
        if closure is None:
            return frozenset(terms)
        return apply_closure({"x": terms}, closure)["x"]

    profiles = {key: close(terms) for key, terms in raw_profiles.items()}
    weights = idf_weights(profiles)
    index = build_index(profiles)
    base_totals = {
        key: sum(weights.get(term, 1.0) for term in terms) for key, terms in profiles.items()
    }

    top1 = top5 = top10 = 0
    reciprocal_ranks: list[float] = []
    evaluated = 0
    for disease in eligible:
        case_raw, remaining_raw = split_profile(raw_profiles[disease], seed=seed)
        if len(remaining_raw) < 3:
            continue
        case = close(case_raw)
        totals = dict(base_totals)
        if hold_out_case:
            remaining = close(remaining_raw)
            totals[disease] = sum(weights.get(term, 1.0) for term in remaining)

        ranking = rank_candidates(case, profiles, weights, index, totals)
        if hold_out_case:
            case_total = sum(weights.get(term, 1.0) for term in case)
            intersection = sum(weights.get(term, 1.0) for term in case & remaining)
            union = case_total + totals[disease] - intersection
            true_score = intersection / union if union > 0 else 0.0
            ranking = [(key, score) for key, score in ranking if key != disease]
            ranking.append((disease, true_score))
            ranking.sort(key=lambda item: (-item[1], item[0]))

        rank_of_truth = next(
            (position for position, (key, _) in enumerate(ranking, 1) if key == disease),
            None,
        )
        if rank_of_truth is None:
            continue
        evaluated += 1
        top1 += rank_of_truth == 1
        top5 += rank_of_truth <= 5
        top10 += rank_of_truth <= 10
        reciprocal_ranks.append(1.0 / rank_of_truth)
    return {
        "evaluated": evaluated,
        "candidates": len(profiles),
        "top1_accuracy": round(top1 / evaluated, 4) if evaluated else 0.0,
        "top5_accuracy": round(top5 / evaluated, 4) if evaluated else 0.0,
        "top10_accuracy": round(top10 / evaluated, 4) if evaluated else 0.0,
        "mrr": round(sum(reciprocal_ranks) / evaluated, 4) if evaluated else 0.0,
        "random_top1": round(1 / len(profiles), 6) if profiles else 0.0,
    }
