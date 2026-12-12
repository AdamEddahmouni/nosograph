#!/usr/bin/env python
"""Execute the pre-registered NV-1 evidence-independence contract.

Builds a synthetic study-lineage corpus with injected duplicates and
known-distinct records, collapses it with a lineage graph, and compares the
result with the engine's current distinct-``source_record_id`` proxy. The real
imported store is read as a descriptive side channel. The contract is loaded
from disk and never edited; its verdict is derived mechanically from the
pre-registered thresholds.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

from med_research.biomed.evidence_lineage import lineage_metrics, simulate_lineage_corpus
from med_research.biomed.research_contract import ClaimsLedger, artifact_ref, load_contract

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACT = (
    REPO_ROOT
    / "data"
    / "reports"
    / "research"
    / "contracts"
    / "hyp_nv_evidence_independence.v1.json"
)
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"
DEFAULT_STORE = REPO_ROOT / "data" / "biomedical.sqlite3"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def _real_store_records(path: Path) -> list[dict[str, object]]:
    """Read stored evidence as lineage records, or return none when absent."""
    if not path.exists():
        return []
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "select source_record_id, evidence_json from claim_evidence"
        ).fetchall()
    finally:
        connection.close()
    records: list[dict[str, object]] = []
    for source_record_id, payload in rows:
        evidence = json.loads(payload) if payload else {}
        records.append(
            {
                "source_record_id": source_record_id or evidence.get("source_record_id"),
                "citation_ids": evidence.get("citation_ids") or [],
                "source_url": evidence.get("source_url"),
                "attributes": evidence.get("attributes") or {},
            }
        )
    return records


def run(args: argparse.Namespace) -> dict[str, Any]:
    contract = load_contract(args.contract)

    corpus = simulate_lineage_corpus(
        studies=args.studies,
        copies=args.copies,
        distinct_pair_count=args.distinct_pairs,
        seed=args.seed,
    )
    metrics = lineage_metrics(
        corpus.records,
        duplicate_pairs=corpus.duplicate_pairs,
        distinct_pairs=corpus.distinct_pairs,
    )
    observed = metrics.as_observed()

    store_records = [] if args.skip_real_store else _real_store_records(args.store)
    store_readout: dict[str, Any] | None = None
    if store_records:
        store_metrics = lineage_metrics(store_records)
        store_readout = store_metrics.as_dict()

    results_path = args.output_dir / f"nv_evidence_independence_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "parameters": {
            "seed": args.seed,
            "studies": args.studies,
            "copies": args.copies,
            "distinct_pairs": args.distinct_pairs,
        },
        "synthetic": metrics.as_dict(),
        "real_store": {
            "path": str(_portable_path(args.store)),
            "available": bool(store_records),
            "readout": store_readout,
        },
        "observed": observed,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    store_note = (
        f"real store {store_readout['records']} records, reduction "
        f"{store_readout['lineage_reduction_fraction']:.3f}"
        if store_readout
        else "real store unavailable"
    )
    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"Evidence independence: duplicate collapse {observed['duplicate_collapse_rate']:.3f}, "
            f"false merge {observed['false_merge_rate']:.3f}, lineage reduction "
            f"{observed['lineage_reduction_fraction']:.3f} on the synthetic corpus; {store_note}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "evidence-independence drill")],
        limitations=[
            "Synthetic duplicates share a strong identifier per study; real duplicates may carry only weak or missing identifiers.",
            "The real store currently stores only source_record_id as an identity token, so lineage cannot reduce it further.",
            "Lineage collapse is an upper bound on source independence; it does not estimate patient overlap.",
        ],
    )

    return {
        "contract": {"id": contract.contract_id, "hash": contract.content_hash},
        "observed": observed,
        "synthetic": metrics.as_dict(),
        "real_store": payload["real_store"],
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--skip-real-store", action="store_true")
    parser.add_argument("--studies", type=int, default=60)
    parser.add_argument("--copies", type=int, default=2)
    parser.add_argument("--distinct-pairs", type=int, default=60)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
