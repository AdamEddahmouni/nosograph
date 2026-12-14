"""Orphanet HPO phenotype annotations (CC-BY-4.0).

``en_product4.xml`` from Orphadata lists, per ORPHA code, the HPO terms
annotated to a rare disease with a frequency band. It is a phenotype source for
diseases that have no HPOA annotation under their MONDO id, reached through the
MONDO->ORPHANET cross-references already present in the store.

Attribution: Orphanet (https://www.orphadata.com/), CC-BY-4.0.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

__all__ = [
    "DEFAULT_ORPHANET_PATH",
    "OrphanetDisorder",
    "load_orphanet_phenotypes",
    "parse_orphanet_phenotypes",
]

DEFAULT_ORPHANET_PATH = Path("src/data/orphanet/en_product4.xml")

#: Frequency bands, most frequent first. Excluded annotations are dropped.
_FREQUENCY_RANK: tuple[tuple[str, int], ...] = (
    ("very frequent", 4),
    ("frequent", 3),
    ("occasional", 2),
    ("very rare", 1),
    ("excluded", 0),
)


def _frequency_rank(value: str) -> int:
    lowered = (value or "").strip().lower()
    for prefix, rank in _FREQUENCY_RANK:
        if lowered.startswith(prefix):
            return rank
    return 1


@dataclass(frozen=True)
class OrphanetDisorder:
    """Phenotypes for one ORPHA code, ordered by frequency then label."""

    orpha_code: str
    name: str
    phenotype_ids: tuple[str, ...]
    phenotypes: tuple[str, ...]


def parse_orphanet_phenotypes(path: Path) -> dict[str, OrphanetDisorder]:
    """Parse ``en_product4.xml`` into ORPHA code -> :class:`OrphanetDisorder`."""
    root = ET.parse(Path(path)).getroot()
    disorders: dict[str, OrphanetDisorder] = {}
    for status in root.iter("HPODisorderSetStatus"):
        disorder = status.find("Disorder")
        if disorder is None:
            continue
        code = (disorder.findtext("OrphaCode") or "").strip()
        if not code:
            continue
        name = ""
        for element in disorder.findall("Name"):
            if element.get("lang") == "en":
                name = (element.text or "").strip()
                break
        entries: list[tuple[int, str, str]] = []
        for association in disorder.iter("HPODisorderAssociation"):
            hp_id = (association.findtext("HPO/HPOId") or "").strip()
            term = (association.findtext("HPO/HPOTerm") or "").strip()
            frequency = association.findtext("HPOFrequency/Name") or ""
            rank = _frequency_rank(frequency)
            if hp_id and rank > 0:
                entries.append((rank, term or hp_id, hp_id))
        entries.sort(key=lambda item: (-item[0], item[1].lower()))
        disorders[code] = OrphanetDisorder(
            orpha_code=code,
            name=name,
            phenotype_ids=tuple(hp_id for _, _, hp_id in entries),
            phenotypes=tuple(label for _, label, _ in entries),
        )
    return disorders


@lru_cache(maxsize=4)
def load_orphanet_phenotypes(path: str | None = None) -> dict[str, OrphanetDisorder]:
    """Cached parse of the Orphanet phenotype file; empty when it is absent."""
    resolved = Path(path) if path else DEFAULT_ORPHANET_PATH
    if not resolved.is_file():
        return {}
    return parse_orphanet_phenotypes(resolved)
