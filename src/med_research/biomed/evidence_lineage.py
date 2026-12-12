"""Study-lineage deduplication of evidence records (NosoVolution NV-1).

Pre-registered in ``hyp_nv_evidence_independence``. The engine's current
independence proxy is ``len({source_record_id})``: two records of the same
study that arrived under different record ids count as independent. This
module builds a lineage graph from the identifiers a record actually carries
(record id, citation ids, source URL, structured attributes such as PMID, DOI,
trial accession or variant id), collapses connected components, and measures
whether the collapse removes injected duplicates without merging distinct
studies.

Everything here is pure and deterministic: the synthetic corpus is generated
from a seed, and the real-store read-out is supplied by the caller.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

__all__ = [
    "LineageCorpus",
    "LineageMetrics",
    "build_lineage_components",
    "lineage_metrics",
    "normalize_identifier",
    "record_identifiers",
    "simulate_lineage_corpus",
]

_DOI_PREFIX = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", re.IGNORECASE)
_PMID_PREFIX = re.compile(r"^(?:pmid:?\s*|pubmed:?\s*)", re.IGNORECASE)
_NCT_PREFIX = re.compile(r"^(?:nct:?\s*|nctid:?\s*)", re.IGNORECASE)
_VCV_PREFIX = re.compile(r"^(?:vcf:?\s*|vcv:?\s*)", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")

#: Attribute keys that carry a study or record identity.
IDENTIFIER_ATTRIBUTE_KEYS: tuple[str, ...] = (
    "pmid",
    "pubmed_id",
    "doi",
    "trial_id",
    "nct_id",
    "variant_id",
    "vcv_id",
    "accession",
)


def normalize_identifier(value: object, *, kind: str = "generic") -> str:
    """Return one canonical identifier token, or ``""`` when unusable.

    DOI prefixes and case are normalized, PMID/NCT/VCV values get a stable
    namespace prefix, and everything else is lowercased with whitespace
    collapsed. Normalization is deliberately conservative: it never strips a
    discriminator, because two records that differ only in a suffix are not
    assumed to be the same study.
    """
    if value is None:
        return ""
    text = _WHITESPACE.sub(" ", str(value)).strip()
    if not text:
        return ""
    if kind == "doi" or _DOI_PREFIX.match(text):
        return "doi:" + _DOI_PREFIX.sub("", text).strip().lower()
    if kind == "pmid" or _PMID_PREFIX.match(text):
        digits = _PMID_PREFIX.sub("", text).strip()
        return f"pmid:{digits}" if digits else ""
    if kind == "trial" or _NCT_PREFIX.match(text):
        accession = _NCT_PREFIX.sub("", text).strip().upper()
        if accession and not accession.startswith("NCT"):
            accession = "NCT" + accession
        return f"nct:{accession}" if accession else ""
    if kind == "variant" or _VCV_PREFIX.match(text):
        accession = _VCV_PREFIX.sub("", text).strip().upper()
        if accession and not accession.startswith("VCV"):
            accession = "VCV" + accession
        return f"vcv:{accession}" if accession else ""
    return text.lower()


def record_identifiers(record: Mapping[str, object]) -> set[str]:
    """Collect every identity token a record carries.

    ``source_record_id`` is included because it is the current proxy's unit;
    citation ids, the source URL and selected structured attributes are added
    so two records of one study can collapse even when their record ids differ.
    """
    identifiers: set[str] = set()

    record_id = record.get("source_record_id")
    if record_id:
        identifiers.add(normalize_identifier(record_id))

    raw_citations = record.get("citation_ids") or ()
    if isinstance(raw_citations, str):
        citations: tuple[object, ...] = (raw_citations,)
    elif isinstance(raw_citations, (list, tuple, set)):
        citations = tuple(raw_citations)
    else:
        citations = ()
    for citation in citations:
        token = normalize_identifier(citation)
        if token:
            identifiers.add(token)

    source_url = record.get("source_url")
    if source_url:
        identifiers.add(normalize_identifier(source_url))

    attributes = record.get("attributes") or {}
    if isinstance(attributes, Mapping):
        for key in IDENTIFIER_ATTRIBUTE_KEYS:
            value = attributes.get(key)
            if value:
                kind = (
                    "doi"
                    if key == "doi"
                    else "pmid"
                    if "pmid" in key
                    else (
                        "trial"
                        if "trial" in key or key == "nct_id"
                        else ("variant" if "variant" in key or key == "vcv_id" else "generic")
                    )
                )
                token = normalize_identifier(value, kind=kind)
                if token:
                    identifiers.add(token)
    return identifiers


def build_lineage_components(records: Sequence[Mapping[str, object]]) -> list[frozenset[int]]:
    """Connected components of records that share any identifier.

    Deterministic: components are ordered by their smallest record index and
    each component is returned as a frozenset of indices.
    """
    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[max(root_left, root_right)] = min(root_left, root_right)

    owner: dict[str, int] = {}
    for index, record in enumerate(records):
        for identifier in record_identifiers(record):
            if identifier in owner:
                union(index, owner[identifier])
            else:
                owner[identifier] = index

    groups: dict[int, set[int]] = {}
    for index in range(len(records)):
        groups.setdefault(find(index), set()).add(index)
    return [frozenset(group) for group in sorted(groups.values(), key=min)]


@dataclass(frozen=True)
class LineageMetrics:
    """Measured outcome of one lineage-graph run."""

    raw_source_count: int
    lineage_source_count: int
    duplicate_collapse_rate: float
    false_merge_rate: float
    lineage_reduction_fraction: float
    records: int

    def as_observed(self) -> dict[str, float]:
        """The contract metric names, as floats for the claims ledger."""
        return {
            "duplicate_collapse_rate": self.duplicate_collapse_rate,
            "false_merge_rate": self.false_merge_rate,
            "lineage_reduction_fraction": self.lineage_reduction_fraction,
        }

    def as_dict(self) -> dict[str, float | int]:
        return {
            "records": self.records,
            "raw_source_count": self.raw_source_count,
            "lineage_source_count": self.lineage_source_count,
            **self.as_observed(),
        }


def lineage_metrics(
    records: Sequence[Mapping[str, object]],
    *,
    duplicate_pairs: Iterable[tuple[int, int]] = (),
    distinct_pairs: Iterable[tuple[int, int]] = (),
) -> LineageMetrics:
    """Collapse ``records`` and score injected duplicates and known-distinct pairs.

    ``duplicate_collapse_rate`` is the fraction of injected duplicate pairs that
    land in one component; ``false_merge_rate`` is the fraction of known-distinct
    pairs that do. ``lineage_reduction_fraction`` compares components with the
    current distinct-``source_record_id`` proxy.
    """
    components = build_lineage_components(records)
    component_of: dict[int, int] = {}
    for component_index, component in enumerate(components):
        for record_index in component:
            component_of[record_index] = component_index

    duplicates = list(duplicate_pairs)
    distinct = list(distinct_pairs)
    collapse = (
        sum(1.0 for left, right in duplicates if component_of[left] == component_of[right])
        / len(duplicates)
        if duplicates
        else 0.0
    )
    false_merge = (
        sum(1.0 for left, right in distinct if component_of[left] == component_of[right])
        / len(distinct)
        if distinct
        else 0.0
    )
    raw = len(
        {
            normalize_identifier(record.get("source_record_id"))
            for record in records
            if record.get("source_record_id")
        }
    )
    lineage = len(components)
    reduction = 1.0 - (lineage / raw) if raw else 0.0
    return LineageMetrics(
        raw_source_count=raw,
        lineage_source_count=lineage,
        duplicate_collapse_rate=round(collapse, 4),
        false_merge_rate=round(false_merge, 4),
        lineage_reduction_fraction=round(reduction, 4),
        records=len(records),
    )


@dataclass(frozen=True)
class LineageCorpus:
    """A synthetic corpus with known duplicate and known-distinct pairs."""

    records: list[dict[str, object]]
    duplicate_pairs: list[tuple[int, int]]
    distinct_pairs: list[tuple[int, int]]


def simulate_lineage_corpus(
    *,
    studies: int = 60,
    copies: int = 2,
    distinct_pair_count: int = 60,
    seed: int = 0,
) -> LineageCorpus:
    """Build a corpus where each study has ``copies`` records with distinct ids.

    Each copy carries the same study identity under a different
    ``source_record_id``, and the identity channel rotates across PMID, DOI,
    trial accession and variant id so the graph is exercised for every
    identifier type. Distinct-study pairs share no identifier by construction.
    """
    rng = random.Random(seed)
    records: list[dict[str, object]] = []
    families: dict[int, list[int]] = {}
    duplicate_pairs: list[tuple[int, int]] = []
    known_distinct_pairs: list[tuple[int, int]] = []
    channels = ("pmid", "doi", "trial", "variant")
    for study in range(studies):
        # Every copy of a study shares the study's primary identifier; the
        # channel rotates across studies so every identifier type is exercised.
        channel = channels[study % len(channels)]
        family: list[int] = []
        for copy in range(copies):
            attributes: dict[str, object] = {}
            if channel == "pmid":
                attributes["pmid"] = f"{30000000 + study}"
            elif channel == "doi":
                attributes["doi"] = f"10.5555/study.{study}"
            elif channel == "trial":
                attributes["nct_id"] = f"NCT{study:08d}"
            else:
                attributes["variant_id"] = f"VCV{study:09d}"
            records.append(
                {
                    "source_record_id": f"syn:study{study}:copy{copy}",
                    "citation_ids": [],
                    "source_url": None,
                    "attributes": attributes,
                }
            )
            family.append(len(records) - 1)
        families[study] = family
        for other in family[1:]:
            duplicate_pairs.append((family[0], other))

    for _ in range(distinct_pair_count):
        left_study, right_study = rng.sample(sorted(families), 2)
        known_distinct_pairs.append(
            (rng.choice(families[left_study]), rng.choice(families[right_study]))
        )

    return LineageCorpus(
        records=records,
        duplicate_pairs=duplicate_pairs,
        distinct_pairs=known_distinct_pairs,
    )
