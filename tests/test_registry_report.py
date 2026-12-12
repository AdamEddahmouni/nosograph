"""Unit tests for the aggregate registry-quality report (#197)."""

from __future__ import annotations

import pytest

from med_research.diseases.registry_report import build_registry_report, summarize_reports

pytestmark = pytest.mark.unit


def _row(
    disease_id: str,
    tier: str,
    levels: dict[str, str],
    entities: dict[str, int],
) -> dict:
    return {
        "disease_id": disease_id,
        "readiness_tier": tier,
        "modules": {name: {"level": level} for name, level in levels.items()},
        "entity_counts": entities,
    }


def test_summarize_counts_tiers_modules_and_entities():
    rows = [
        _row(
            "a",
            "L2",
            {"gwas": "full", "kg": "partial"},
            {"genes": 2, "drugs": 1, "pathways": 0, "relationships": 3},
        ),
        _row(
            "b",
            "L1",
            {"gwas": "missing"},
            {"genes": 1, "drugs": 0, "pathways": 2, "relationships": 0},
        ),
    ]
    summary = summarize_reports(rows)
    assert summary["registry_size"] == 2
    assert summary["analyzed"] == 2
    assert summary["tier_counts"] == {"L1": 1, "L2": 1}
    assert summary["module_level_counts"]["gwas"] == {"full": 1, "missing": 1}
    assert summary["entity_totals"] == {
        "genes": 3,
        "drugs": 1,
        "pathways": 2,
        "relationships": 3,
    }


def test_summary_is_deterministic_and_fingerprint_sensitive():
    rows = [_row("b", "L1", {"kg": "missing"}, {}), _row("a", "L2", {"kg": "full"}, {})]
    first = summarize_reports(rows)
    second = summarize_reports(list(reversed(rows)))
    assert first == second
    changed = summarize_reports(rows[:1])
    assert changed["fingerprint"] != first["fingerprint"]


def test_build_registry_report_dedupes_and_records_failures():
    seen: list[str] = []

    def fake_coverage(disease_id: str) -> dict:
        seen.append(disease_id)
        if disease_id == "bad":
            raise ValueError("module did not load")
        return _row(disease_id, "L1", {"kg": "partial"}, {})

    report = build_registry_report(["b", "a", "a", "bad"], coverage_fn=fake_coverage)
    assert seen == ["a", "b", "bad"]
    assert report["registry_size"] == 3
    assert report["analyzed"] == 2
    assert report["failed"] == [{"disease_id": "bad", "error": "ValueError: module did not load"}]


@pytest.mark.parametrize("disease_id", ["as", "atopic_dermatitis", "gout", "psa", "pso"])
def test_repaired_curated_modules_load(disease_id: str):
    """Regression: these modules had schema-invalid drugs/relationships files."""
    from med_research.diseases.coverage_report import build_coverage_report

    report = build_coverage_report(disease_id)
    assert report["disease_id"] == disease_id
