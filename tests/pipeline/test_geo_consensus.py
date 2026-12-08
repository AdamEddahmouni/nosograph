"""Unit tests for the GEO-derived consensus signature pipeline."""

from __future__ import annotations

import pytest

from med_research.pipeline.gene_expression.geo import (
    CURATED_CONSENSUS_DISEASES,
    DISEASE_CONSENSUS_GENES,
    build_consensus_signature,
)
from med_research.pipeline.gene_expression.geo_consensus import (
    derive_consensus,
    parse_count_lines,
    parse_sample_name,
)

pytestmark = pytest.mark.unit


def test_parse_sample_name():
    assert parse_sample_name("GSM1_PD101m_T0.txt.gz") == ("PD101m", "T0")
    assert parse_sample_name("GSM2_PAT-9_T6.txt") == ("PAT-9", "T6")
    with pytest.raises(ValueError):
        parse_sample_name("GSM3_PD231m.txt.gz")


def test_parse_count_lines_sums_duplicates_and_skips_junk():
    lines = [
        "Gene symbol\tPD101m_T0\n",
        "STAT1\t10\n",
        "STAT1\t5\n",
        "IRF5\t0\n",
        "bad\trow\textra\n",
        "MX1\t3.7\n",
        "\n",
    ]
    counts = parse_count_lines(lines)
    assert counts == {"STAT1": 15, "MX1": 3}


def _synthetic_samples() -> dict[str, dict[str, int]]:
    samples: dict[str, dict[str, int]] = {}
    for patient in range(5):
        active = {"IFNG": 500 + patient, "GBP5": 400, "HBB": 1000, "ANKRD22": 300}
        cured = {"IFNG": 50, "GBP5": 40, "HBB": 1000, "ANKRD22": 30}
        samples[f"GSM{patient}a_P{patient}_T0.txt.gz"] = active
        samples[f"GSM{patient}b_P{patient}_T6.txt.gz"] = cured
    return samples


def test_derive_consensus_finds_planted_genes():
    signature = derive_consensus(
        _synthetic_samples(),
        case="T0",
        control="T6",
        min_abs_log2=0.5,
        min_consistency=0.6,
        min_abs_t=3.0,
        top_n=10,
    )
    assert {"IFNG", "GBP5", "ANKRD22"} <= set(signature["upregulated"])
    assert "IFNG" not in signature["downregulated"]
    assert signature["provenance"]["paired_patients"] == 5
    entry = signature["upregulated"]["IFNG"]
    assert entry["fold_change"] > 1
    assert entry["consistency"] == 1.0
    # HBB has a constant raw count but the library composition differs, so
    # CPM can still rank it as changed -- a documented limitation, not a bug.
    assert (
        signature["upregulated"]["IFNG"]["fold_change"]
        > signature["upregulated"]["ANKRD22"]["fold_change"]
    )


def test_derive_consensus_requires_pairs():
    with pytest.raises(ValueError, match="paired patients"):
        derive_consensus({"GSM1_P1_T0.txt.gz": {"A": 10}}, min_patients=1)


def test_tuberculosis_is_registered_as_l3_derived_consensus():
    assert "tuberculosis" in CURATED_CONSENSUS_DISEASES
    signature = DISEASE_CONSENSUS_GENES["tuberculosis"]
    assert signature["upregulated"] and signature["downregulated"]
    entry = next(iter(signature["upregulated"].values()))
    assert entry["source"] == "geo_derived_consensus"
    assert entry["study_accessions"] == ["GSE279063"]


def test_runtime_signature_reports_derived_provenance():
    payload = build_consensus_signature([{"accession": "GSE279063"}], disease="tuberculosis")
    assert payload["source"] == "geo_derived_consensus"
    assert payload["provenance"]["study_accessions"] == ["GSE279063"]
    assert payload["provenance"]["reproducible_from_repository"] is True
    entry = next(iter(payload["upregulated"].values()))
    assert entry["provenance_status"] == "study_accessions_recorded"


def test_curated_disease_provenance_is_unchanged():
    payload = build_consensus_signature([{"accession": "GSE1"}], disease="sle")
    assert payload["source"] == "curated_literature_consensus"
    assert payload["provenance"]["study_accessions"] == []
    entry = next(iter(payload["upregulated"].values()))
    assert entry["source"] == "curated_literature_consensus"
    assert entry["provenance_status"] == "study_accessions_not_recorded"


def test_tier_model_promotes_tuberculosis_to_l3():
    from med_research.diseases.tier_model import compute_tier

    assert compute_tier("tuberculosis", {}) == "L3"
    # A disease outside the consensus set is not silently promoted.
    assert compute_tier("not_a_disease_in_registry", {}) != "L3"
