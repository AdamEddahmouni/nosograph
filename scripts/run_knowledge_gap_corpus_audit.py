#!/usr/bin/env python
"""Knowledge-gap audit over the imported multi-source store (#202).

Follow-up to ``hyp_2a6c3acc69e8`` (supported on a 10-evidence fixture). This
run uses the real canonical store read-only: HPOA, MONDO, HPO and legacy
curated projections, with 169k+ evidence records. The cohort is the curated
modules whose MONDO id has HPOA phenotype claims, and the unknown-condition
control is kept.

The engine is unchanged. The contract is registered before the analysis, and
the report records denominators so category presence is never mistaken for a
corpus-wide prevalence estimate.

Example::

    python scripts/run_knowledge_gap_corpus_audit.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from med_research.biomed.knowledge_gaps import KnowledgeGapEngine
from med_research.biomed.repository import BiomedicalRepository
from med_research.biomed.research_contract import (
    Baseline,
    ClaimsLedger,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    artifact_ref,
    pre_register,
)
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "biomedical.sqlite3"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"

#: Curated modules anchored in the imported HPOA pool (see #200 coverage).
COHORT: tuple[str, ...] = (
    "MONDO:0005147",  # t1d
    "MONDO:0007915",  # sle
    "MONDO:0008383",  # ra
    "MONDO:0010030",  # ss
)
UNKNOWN_CONDITION = "MONDO:9999999"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def store_fingerprint(repository: BiomedicalRepository) -> dict[str, Any]:
    """Identify the store by its active snapshots, not by a local path or mtime."""
    snapshots = repository.list_active_snapshots()
    lines = sorted(
        f"{snapshot.resource_name}|{snapshot.version}|{snapshot.checksum}" for snapshot in snapshots
    )
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return {
        "active_snapshots": len(snapshots),
        "resources": sorted({snapshot.resource_name for snapshot in snapshots}),
        "sha256": digest,
    }


def build_contract(
    *, fingerprint: dict[str, Any], cohort: tuple[str, ...], db_path: Path
) -> HypothesisContract:
    return HypothesisContract(
        title="Knowledge-gap categories persist on the full imported multi-source store",
        question=(
            "On the real imported store (not a fixture), does the gap engine still "
            "produce evidence-backed gaps in more than one category for the "
            "HPOA-anchored curated modules, and at what rate per claim?"
        ),
        rationale=(
            "The first audit was supported on 8 claims / 10 evidence records. If "
            "category breadth disappears at 100x scale, the fixture result was an "
            "artifact; if it grows, the engine is at least stable on real data. "
            "Denominators keep category presence from becoming a prevalence claim."
        ),
        data_sources=[
            f"canonical store {_portable_path(db_path)}",
            "active resources: " + ", ".join(fingerprint["resources"]),
            f"active snapshot fingerprint: sha256:{fingerprint['sha256'][:16]}...",
            "cohort: " + ", ".join(cohort),
            f"unknown-condition control: {UNKNOWN_CONDITION}",
        ],
        predictions=[
            Prediction(
                statement="The cohort produces at least one gap",
                metric="total_gaps",
                direction="at_least",
                threshold=1,
            ),
            Prediction(
                statement="At least two distinct gap categories are represented",
                metric="categories_present",
                direction="at_least",
                threshold=2,
            ),
            Prediction(
                statement="At least half of the gaps name a claim or evidence record",
                metric="evidence_backed_fraction",
                direction="at_least",
                threshold=0.5,
            ),
        ],
        baseline=Baseline(
            name="no imported evidence",
            description="An unknown condition yields a no_claims report with zero gaps.",
        ),
        metrics=[
            MetricSpec(
                name="total_gaps",
                definition="Sum of gaps across the cohort's per-condition reports.",
            ),
            MetricSpec(
                name="categories_present",
                definition="Distinct gap categories across the cohort.",
            ),
            MetricSpec(
                name="evidence_backed_fraction",
                definition="Fraction of gaps with at least one claim id or evidence id.",
            ),
            MetricSpec(
                name="gaps_per_1000_claims",
                definition="Total gaps divided by analyzed claims, times 1000 (descriptive).",
                unit="gaps/1000 claims",
            ),
        ],
        controls=Controls(
            positive="Every analyzed condition's claims must appear in the report coverage.",
            negative=(
                f"{UNKNOWN_CONDITION} is absent from the store and must report "
                "'no_claims' with zero gaps."
            ),
            confounders=[
                "the store is HPOA-dominated, so phenotype metadata gaps dominate",
                "metadata gaps aggregate per condition and may carry no claim id",
                "the gap engine is descriptive; a gap is a checklist item, not a finding",
            ],
        ),
        analysis_plan=(
            "Open the canonical store read-only, fingerprint its active snapshots, "
            "analyze the anchored-module cohort with KnowledgeGapEngine, and count "
            "gaps, categories, evidence linkage and gaps per 1000 claims. The unknown "
            "condition is analyzed as the negative control."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    if not args.db.is_file():
        raise SystemExit(f"store not found: {args.db}")
    repository = BiomedicalRepository(args.db, read_only=True)
    fingerprint = store_fingerprint(repository)
    contract = build_contract(fingerprint=fingerprint, cohort=COHORT, db_path=args.db)
    contract_path = pre_register(contract, args.output_dir / "contracts")

    engine = KnowledgeGapEngine(repository)
    cohort = engine.analyze_cohort(list(COHORT))
    unknown = engine.analyze_condition(UNKNOWN_CONDITION)

    gaps = [gap for report in cohort.reports for gap in report.gaps]
    categories = sorted({gap.category for gap in gaps})
    backed = sum(1 for gap in gaps if gap.claim_ids or gap.evidence_ids)
    claims = sum(report.coverage.claim_count for report in cohort.reports)
    evidence = sum(report.coverage.evidence_count for report in cohort.reports)
    observed = {
        "total_gaps": len(gaps),
        "categories_present": len(categories),
        "evidence_backed_fraction": round(backed / len(gaps), 4) if gaps else 0.0,
    }
    denominators = {
        "cohort_claims": claims,
        "cohort_evidence": evidence,
        "gaps_per_1000_claims": round(len(gaps) / claims * 1000, 4) if claims else 0.0,
        "gaps_by_category": {
            category: sum(1 for gap in gaps if gap.category == category) for category in categories
        },
    }

    results_path = args.output_dir / f"knowledge_gap_corpus_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "store_fingerprint": fingerprint,
        "observed": observed,
        "denominators": denominators,
        "categories": categories,
        "per_condition": [
            {
                "condition_curie": report.condition_curie,
                "condition_label": report.condition_label,
                "status": report.status,
                "total_gaps": report.total_gaps,
                "claim_count": report.coverage.claim_count,
                "evidence_count": report.coverage.evidence_count,
                "counts_by_category": report.counts_by_category,
                "counts_by_severity": report.counts_by_severity,
                "source_names": report.coverage.source_names,
            }
            for report in cohort.reports
        ],
        "shared_categories": cohort.shared_categories,
        "category_presence": cohort.category_presence,
        "control_unknown_condition": {
            "status": unknown.status,
            "total_gaps": unknown.total_gaps,
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"Knowledge-gap audit on the imported store ({claims} claims / {evidence} evidence): "
            f"{observed['total_gaps']} gaps in {observed['categories_present']} categories, "
            f"{observed['evidence_backed_fraction']:.2f} evidence-backed, "
            f"{denominators['gaps_per_1000_claims']:.1f} gaps per 1000 claims; "
            f"unknown condition control -> {unknown.status}/{unknown.total_gaps} gaps."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "corpus gap report")],
        limitations=[
            "One store snapshot, dominated by HPOA phenotype evidence.",
            "Category counts are descriptive; they are not a corpus-wide prevalence estimate.",
            "Gaps are checklist items needing domain review, not findings.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "store_fingerprint": fingerprint,
        "observed": observed,
        "denominators": denominators,
        "categories": categories,
        "shared_categories": cohort.shared_categories,
        "control_unknown_condition": payload["control_unknown_condition"],
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
