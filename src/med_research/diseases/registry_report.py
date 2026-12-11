"""Aggregate registry-quality report across every listed disease module.

The atlas shows one module at a time, so the shape of the ~10k-module registry
is invisible: a change in the scaffold / partial / curated mix or in a module's
coverage level has no tracked signal. This module sweeps the registry exactly
once and reduces the per-module coverage reports to deterministic counts plus a
content fingerprint. A module that fails to load is recorded, not fatal.

The output contains no timestamps or run ids, so the same tree always produces
byte-identical JSON.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable, Iterable

from med_research.diseases.base import Disease
from med_research.diseases.coverage_report import build_coverage_report

__all__ = ["build_registry_report", "summarize_reports"]

CoverageFn = Callable[[str], dict]


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def summarize_reports(
    reports: Iterable[dict],
    failed: Iterable[dict] = (),
) -> dict:
    """Reduce per-module coverage reports to tier, module and entity counts."""
    rows = list(reports)
    failures = sorted(failed, key=lambda row: str(row.get("disease_id")))
    tier_counts: dict[str, int] = {}
    module_levels: dict[str, dict[str, int]] = {}
    entity_totals = {"genes": 0, "drugs": 0, "pathways": 0, "relationships": 0}
    for row in rows:
        tier = str(row.get("readiness_tier") or "unknown")
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        for module, coverage in (row.get("modules") or {}).items():
            level = str(coverage.get("level") or "unknown")
            module_levels.setdefault(str(module), {})
            module_levels[str(module)][level] = module_levels[str(module)].get(level, 0) + 1
        for key in entity_totals:
            entity_totals[key] += int((row.get("entity_counts") or {}).get(key) or 0)
    payload = {
        "registry_size": len(rows) + len(failures),
        "analyzed": len(rows),
        "failed": failures,
        "tier_counts": dict(sorted(tier_counts.items())),
        "module_level_counts": {
            module: dict(sorted(levels.items())) for module, levels in sorted(module_levels.items())
        },
        "entity_totals": entity_totals,
    }
    payload["fingerprint"] = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    return payload


def build_registry_report(
    disease_ids: Iterable[str] | None = None,
    *,
    coverage_fn: CoverageFn = build_coverage_report,
) -> dict:
    """Sweep every module exactly once and aggregate the coverage reports."""
    unique_ids = sorted(set(disease_ids if disease_ids is not None else Disease.list_all()))
    reports: list[dict] = []
    failed: list[dict] = []
    for disease_id in unique_ids:
        try:
            reports.append(coverage_fn(disease_id))
        except Exception as exc:  # one bad module must not abort the sweep
            failed.append({"disease_id": disease_id, "error": f"{type(exc).__name__}: {exc}"})
    return summarize_reports(reports, failed)
