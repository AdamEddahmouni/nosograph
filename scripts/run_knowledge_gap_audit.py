#!/usr/bin/env python
"""Knowledge-gap audit over imported biomedical evidence (#88).

Workflow (the trust layer in action):

1. Import the ClinVar, GWAS Catalog and PubMed corpus fixtures into a fresh
   canonical biomedical store (rebuilt deterministically under ``src/data/``).
2. Run the existing :class:`KnowledgeGapEngine` over a small cohort of the
   conditions those sources annotate.
3. Pre-register the contract from the design, write the full cohort report as
   the results artifact, and append the outcome to the claims ledger.

The engine itself is unchanged: this script only exercises it end-to-end on
real imported evidence and records the outcome.

Example::

    python scripts/run_knowledge_gap_audit.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from med_research.biomed.imports.clinvar_adapter import ClinVarImportAdapter
from med_research.biomed.imports.gwas_catalog_adapter import GwasCatalogImportAdapter
from med_research.biomed.imports.pubmed_corpus_adapter import PubMedCorpusAdapter
from med_research.biomed.imports.service import ImportService
from med_research.biomed.knowledge_gaps import KnowledgeGapEngine
from med_research.biomed.models import ResourcePolicy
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
DEFAULT_DB_PATH = REPO_ROOT / "src" / "data" / "knowledge_gap_audit" / "biomedical.sqlite3"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"

#: Conditions annotated by the imported fixtures (SLE, RA, T1D).
COHORT = ("MONDO:0007915", "MONDO:0008383", "MONDO:0005147")
#: Exact disease joins used where the source emits EFO ids.
MONDO_MAPPINGS = {"EFO:0000685": "MONDO:0008383"}


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def _policy(resource: str, license_id: str, license_url: str) -> ResourcePolicy:
    return ResourcePolicy(
        resource_name=resource,
        license_id=license_id,
        license_url=license_url,
        redistribution_policy="user_supplied",
    )


def _bundles():
    fixtures = REPO_ROOT / "tests" / "fixtures" / "biomed"
    yield ClinVarImportAdapter().parse(
        fixtures / "clinvar" / "minimal.json",
        _policy("clinvar", "NCBI-ClinVar", "https://www.ncbi.nlm.nih.gov/clinvar/docs/"),
        version="fixture-v1",
    )
    yield GwasCatalogImportAdapter().parse(
        fixtures / "gwas_catalog" / "minimal.tsv",
        _policy("gwas_catalog", "EMBL-EBI-ToU", "https://www.ebi.ac.uk/about/terms-of-use"),
        version="fixture-v1",
        mondo_mappings=MONDO_MAPPINGS,
    )
    yield PubMedCorpusAdapter().parse(
        fixtures / "pubmed" / "minimal.json",
        _policy("pubmed", "NCBI-terms", "https://www.ncbi.nlm.nih.gov/home/about/policies/"),
        version="fixture-v1",
        mondo_mappings=MONDO_MAPPINGS,
    )


def build_repository(db_path: Path) -> tuple[BiomedicalRepository, dict[str, int]]:
    """Rebuild the store from the fixtures and return it with import counts."""
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    repository = BiomedicalRepository(db_path)
    repository.initialize()
    service = ImportService(repository)
    counts = {"bundles": 0, "claims": 0, "evidence": 0, "entities": 0}
    for bundle in _bundles():
        report = service.import_bundle(bundle, activate=True)
        counts["bundles"] += 1
        counts["claims"] += report.counts.claims
        counts["evidence"] += report.counts.evidence
        counts["entities"] += report.counts.entities
    return repository, counts


def build_contract(*, import_counts: dict[str, int], cohort: tuple[str, ...]) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    return HypothesisContract(
        title="Knowledge-gap audit over imported multi-source evidence",
        question=(
            "When ClinVar, GWAS Catalog and PubMed corpus evidence are imported "
            "into one canonical store, does the gap engine produce actionable, "
            "evidence-backed gaps for the annotated conditions, with more than "
            "one gap category represented?"
        ),
        rationale=(
            "A gap engine that only ever finds metadata gaps (or nothing) is not "
            "useful for target prioritization. Pre-registering the minimum "
            "category breadth and evidence linkage keeps an empty audit from "
            "being reported as success."
        ),
        data_sources=[
            f"fixture imports: {import_counts['bundles']} bundles, "
            f"{import_counts['entities']} entities, {import_counts['claims']} claims, "
            f"{import_counts['evidence']} evidence records",
            "ClinVar minimal.json, GWAS Catalog minimal.tsv, PubMed corpus minimal.json",
            "cohort: " + ", ".join(cohort),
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
            description="An empty store yields a no_claims report with zero gaps.",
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
        ],
        controls=Controls(
            positive="The imported claims must appear in the report coverage.",
            negative="A condition absent from the store reports status 'no_claims' with zero gaps.",
            confounders=[
                "fixture evidence is small: category presence is not a curation estimate",
                "metadata gaps aggregate per condition and may carry no claim id",
                "the gap engine is descriptive; a gap is a checklist item, not a finding",
            ],
        ),
        analysis_plan=(
            "Import the three fixtures, analyze the cohort with KnowledgeGapEngine, "
            "and count gaps, categories and evidence linkage. The full cohort report "
            "is the artifact; the metrics are evaluated against the thresholds above."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    repository, import_counts = build_repository(args.db)
    engine = KnowledgeGapEngine(repository)
    cohort = engine.analyze_cohort(list(COHORT))
    empty = engine.analyze_condition("MONDO:9999999")

    gaps = [gap for report in cohort.reports for gap in report.gaps]
    categories = sorted({gap.category for gap in gaps})
    backed = sum(1 for gap in gaps if gap.claim_ids or gap.evidence_ids)
    observed = {
        "total_gaps": len(gaps),
        "categories_present": len(categories),
        "evidence_backed_fraction": round(backed / len(gaps), 4) if gaps else 0.0,
    }

    contract = build_contract(import_counts=import_counts, cohort=COHORT)
    contract_path = pre_register(contract, args.output_dir / "contracts")

    results_path = args.output_dir / f"knowledge_gap_audit_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "db_path": str(_portable_path(args.db)),
        "import_counts": import_counts,
        "observed": observed,
        "categories": categories,
        "per_condition": [
            {
                "condition_curie": report.condition_curie,
                "condition_label": report.condition_label,
                "status": report.status,
                "total_gaps": report.total_gaps,
                "counts_by_category": report.counts_by_category,
                "counts_by_severity": report.counts_by_severity,
                "coverage_source_names": report.coverage.source_names,
            }
            for report in cohort.reports
        ],
        "shared_categories": cohort.shared_categories,
        "category_presence": cohort.category_presence,
        "control_unknown_condition": {
            "status": empty.status,
            "total_gaps": empty.total_gaps,
        },
        "gaps": [gap.model_dump(mode="json") for gap in gaps],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    ledger = ClaimsLedger(args.output_dir / "claims_ledger.jsonl")
    record = ledger.append(
        contract,
        observed=observed,
        summary=(
            f"Knowledge-gap audit over {import_counts['claims']} imported claims: "
            f"{observed['total_gaps']} gaps in {observed['categories_present']} categories, "
            f"{observed['evidence_backed_fraction']:.2f} evidence-backed; "
            f"unknown condition control -> {empty.status}/{empty.total_gaps} gaps."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "cohort gap report")],
        limitations=[
            "Fixture-scale evidence; category presence is not a corpus-wide estimate.",
            "Gaps are descriptive checklist items needing domain review, not findings.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "import_counts": import_counts,
        "observed": observed,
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
