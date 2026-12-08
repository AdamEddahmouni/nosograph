#!/usr/bin/env python
"""Scan a persistent PubMed corpus for contradicting claims (#87).

Workflow (the trust layer in action):

1. Retrieve the disease's configured PubMed queries through Europe PMC and
   persist the corpus under ``src/data/contradictions/`` (``--offline`` reuses
   it without touching the network).
2. Extract stance-bearing claims with the workspace's deterministic rules
   (no LLM), then find and rank entities with both supporting and
   contradicting evidence.
3. Pre-register the contract from the design, write the results artifact and
   append the outcome to the claims ledger.

A synthetic positive control (a known "improved" / "failed to improve" pair for
one of the disease's drugs) proves the scan can detect a contradiction when one
exists; it is reported as a control, never folded into the metrics.

Example::

    python scripts/run_contradiction_scan.py --disease sle --max-per-query 25
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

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
from med_research.diseases.base import Disease
from med_research.pipeline.evidence.gatherer import search_europe_pmc
from med_research.pipeline.evidence_workspace.contradictions import (
    find_contradictions,
    summarize_contradictions,
)
from med_research.pipeline.evidence_workspace.extraction import extract_claims
from med_research.pipeline.evidence_workspace.schemas import EvidenceRecord
from med_research.timeutil import iso_utc

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "src" / "data" / "contradictions"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def europe_pmc_query(query: str) -> str:
    """Translate a PubMed query into one Europe PMC can execute.

    Europe PMC does not understand PubMed's bracket field tags
    (``[Title/Abstract]``); free text is searched in titles/abstracts by
    default, so the tags are stripped and whitespace collapsed. The executed
    query is stored in the corpus payload next to the original.
    """
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", "", query)).strip()


def fetch_corpus(
    disease_id: str,
    *,
    cache_dir: Path,
    max_per_query: int,
    offline: bool,
) -> dict[str, Any]:
    """Return the persisted corpus for a disease, retrieving it when allowed."""
    cache_path = cache_dir / f"{disease_id}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    if offline:
        raise SystemExit(
            f"--offline requested but no cached corpus for '{disease_id}' at {cache_path}"
        )
    queries = list(Disease(disease_id).config.get("PUBMED_QUERIES") or [])
    if not queries:
        raise SystemExit(f"no PUBMED_QUERIES configured for '{disease_id}'")
    executed: list[str] = []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query in queries:
        epmc_query = europe_pmc_query(query)
        if not epmc_query:
            continue
        executed.append(epmc_query)
        for item in search_europe_pmc(epmc_query, "pubmed", max_per_query):
            pmid = str(item.get("id") or "").strip()
            if not pmid or pmid in seen:
                continue
            seen.add(pmid)
            items.append(item)
    payload = {
        "disease_id": disease_id,
        "retrieved_at": iso_utc(),
        "queries": queries,
        "executed_queries": executed,
        "items": items,
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return payload


def to_evidence_records(items: list[dict[str, Any]], terms: list[str]) -> list[EvidenceRecord]:
    """Map Europe PMC result dicts to workspace evidence records."""
    records: list[EvidenceRecord] = []
    for item in items:
        pmid = str(item.get("id") or "").strip()
        if not pmid:
            continue
        year = str(item.get("year") or "")
        published = date(int(year), 1, 1) if year.isdigit() else None
        records.append(
            EvidenceRecord(
                evidence_id=f"pmid:{pmid}",
                source="pubmed",
                native_id=pmid,
                source_ids=[pmid],
                title=str(item.get("title") or "Untitled"),
                url=str(item.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"),
                snippet=str(item.get("snippet") or ""),
                published_date=published,
                evidence_type="literature",
                query_context=terms,
            )
        )
    return records


def positive_control(disease_id: str) -> dict[str, Any]:
    """Prove the pipeline detects a planted contradiction for a module drug."""
    drugs = Disease(disease_id).load_drugs().get("drugs", [])
    if not drugs:
        return {"detected": False, "reason": "no drugs in the module"}
    name = str(drugs[0].get("name") or drugs[0].get("id") or "")
    records = [
        EvidenceRecord(
            evidence_id="control:supports",
            source="pubmed",
            native_id="control-supports",
            title="Positive control",
            url="https://example.org/control-supports",
            snippet=f"{name} improved disease activity in the trial.",
            evidence_type="RCT",
        ),
        EvidenceRecord(
            evidence_id="control:contradicts",
            source="pubmed",
            native_id="control-contradicts",
            title="Negative control",
            url="https://example.org/control-contradicts",
            snippet=f"{name} failed to improve disease activity in the trial.",
            evidence_type="RCT",
        ),
    ]
    claims = extract_claims(records, disease_id, enable_llm=False).claims
    found = find_contradictions(claims)
    return {
        "detected": any(
            c.subject_id == drugs[0].get("id") or c.subject_name == name for c in found
        ),
        "drug": name,
        "contradictions": len(found),
    }


def build_contract(
    *,
    disease_id: str,
    corpus: dict[str, Any],
    record_count: int,
    max_per_query: int,
) -> HypothesisContract:
    """The pre-registered question, predictions, metrics and controls."""
    return HypothesisContract(
        title=f"Literature contradiction scan for {disease_id}",
        question=(
            f"For the persistent PubMed corpus of {disease_id}, does the extracted "
            "evidence contain entities with both supporting and contradicting claims, "
            "at least one of them a drug, with a top-ranked disagreement above a "
            "minimal provenance bar?"
        ),
        rationale=(
            "A contradiction engine is only meaningful if the literature actually "
            "disagrees about a tracked entity. Pre-registering the minimum bar keeps "
            "an empty or single-sided corpus from being reported as a success."
        ),
        data_sources=[
            f"Europe PMC PubMed retrieval, {len(corpus.get('queries') or [])} configured queries, "
            f"{record_count} records, retrieved_at {corpus.get('retrieved_at', 'unknown')}",
            f"max results per query: {max_per_query}",
            "deterministic rules extraction (no LLM)",
            f"curated disease module: {disease_id}",
        ],
        predictions=[
            Prediction(
                statement="At least one entity has both supporting and contradicting claims",
                metric="contradiction_subjects",
                direction="at_least",
                threshold=1,
            ),
            Prediction(
                statement="At least one contested entity is a drug",
                metric="drug_contradictions",
                direction="at_least",
                threshold=1,
            ),
            Prediction(
                statement="The top contradiction's score is at least 3.0",
                metric="top_contradiction_score",
                direction="at_least",
                threshold=3.0,
            ),
        ],
        baseline=Baseline(
            name="concordant literature",
            description=(
                "A literature with no disagreement yields zero contested entities; "
                "any finding must clear the score bar rather than mere existence."
            ),
        ),
        metrics=[
            MetricSpec(
                name="contradiction_subjects",
                definition="Entities with at least one supporting and one contradicting claim.",
            ),
            MetricSpec(
                name="drug_contradictions",
                definition="Contested entities whose subject type is 'drug'.",
            ),
            MetricSpec(
                name="top_contradiction_score",
                definition=(
                    "Score of the top-ranked contradiction: weaker_side_sources * 2 "
                    "+ mean confidence + 0.1 * independent sources."
                ),
            ),
        ],
        controls=Controls(
            positive=(
                "A synthetic pair ('improved' vs 'failed to improve') for the module's "
                "first drug must be detected by the same pipeline."
            ),
            negative=(
                "Neutral relationships (associated_with) cannot produce contradictions; "
                "a corpus with only neutral claims yields zero."
            ),
            confounders=[
                "rule-based polarity is keyword negation: low recall and precision",
                "Europe PMC snippets are truncated to the abstract/title head",
                "the query set, not the whole literature, defines the corpus",
                "a contradiction is not evidence that either study is wrong",
            ],
        ),
        analysis_plan=(
            "Retrieve each configured query, dedupe by PMID, map to evidence records, "
            "extract claims with the deterministic rules, group by subject, and rank "
            "contested subjects. Report the per-subject sides with citations for "
            "hand review."
        ),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    disease_id = args.disease
    corpus = fetch_corpus(
        disease_id,
        cache_dir=args.cache_dir,
        max_per_query=args.max_per_query,
        offline=args.offline,
    )
    terms = list(corpus.get("queries") or [])
    records = to_evidence_records(corpus.get("items") or [], terms)

    contract = build_contract(
        disease_id=disease_id,
        corpus=corpus,
        record_count=len(records),
        max_per_query=args.max_per_query,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    extraction = extract_claims(records, disease_id, enable_llm=False)
    contradictions = find_contradictions(extraction.claims)
    summary = summarize_contradictions(contradictions)
    control = positive_control(disease_id)

    observed = {
        "contradiction_subjects": summary["total"],
        "drug_contradictions": summary["by_subject_type"].get("drug", 0),
        "top_contradiction_score": summary["max_score"],
    }

    results_path = args.output_dir / f"contradiction_scan_{contract.contract_id}.json"
    results_payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "generated_at": iso_utc(),
        "disease_id": disease_id,
        "parameters": {"max_per_query": args.max_per_query},
        "corpus": {
            "retrieved_at": corpus.get("retrieved_at"),
            "queries": len(terms),
            "records": len(records),
        },
        "extraction": {
            "claims": len(extraction.claims),
            "llm_status": extraction.llm_status,
            "warnings": extraction.warnings,
        },
        "observed": observed,
        "summary": summary,
        "positive_control": control,
        "contradictions": [c.to_dict() for c in contradictions[: args.top]],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(results_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    ledger = ClaimsLedger(args.output_dir / "claims_ledger.jsonl")
    record = ledger.append(
        contract,
        observed=observed,
        summary=(
            f"Contradiction scan for {disease_id}: {observed['contradiction_subjects']} contested "
            f"entities ({observed['drug_contradictions']} drugs), top score "
            f"{observed['top_contradiction_score']}; {len(extraction.claims)} claims from "
            f"{len(records)} literature records."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "ranked contradictions")],
        limitations=[
            "Keyword-based polarity; the ranked pairs need hand review before any interpretation.",
            "A contradiction means the literature disagrees, not that either claim is correct.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "observed": observed,
        "claim": {"status": record.status, "summary": record.summary},
        "positive_control": control,
        "results_path": str(results_path),
        "top_contradictions": [
            {
                "subject": c.subject_id,
                "type": c.subject_type,
                "score": c.score,
                "supports": c.supporting.sources,
                "contradicts": c.contradicting.sources,
            }
            for c in contradictions[:5]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disease", default="sle")
    parser.add_argument("--max-per-query", type=int, default=25)
    parser.add_argument("--top", type=int, default=10, help="contradictions stored in the artifact")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--offline", action="store_true", help="use the persisted corpus only")
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
