"""
Evidence Monitor — Continuous Tracking for New Publications & Trial Updates

Takes timestamped snapshots of evidence for tracked entities (drugs, genes,
queries), compares snapshots over time, and generates alerts for:
  - New PubMed publications
  - New clinical trial registrations
  - Trial phase progressions
  - New FDA label approvals
  - Preprint → Published transitions

Usage:
    python evidence_monitor/monitor.py --snapshot       # Take a new snapshot
    python evidence_monitor/monitor.py --diff            # Compare last 2 snapshots
    python evidence_monitor/monitor.py --export-html     # Diff + HTML report
    python evidence_monitor/monitor.py --watch           # Auto-diff every hour
"""

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from med_research.pipeline.evidence.gatherer import gather_evidence
from med_research.pipeline.knowledge_graph.config import load_genes as config_load_genes
from med_research.pipeline.progress import StandardProgress, _tick, cli_progress
from med_research.rate_limiter import rate_limited_sleep
from med_research.timeutil import as_utc, iso_utc, utc_now

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent / "data"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"

last_coverage = None

# ── Tracked entities ────────────────────────────────────────────────────

SLE_TRACKED_QUERIES = [
    "B cell depletion therapy lupus",
    "CAR-T cell therapy lupus",
    "BTK inhibitor lupus",
    "JAK inhibitor lupus",
    "interferon inhibitor lupus",
    "lupus nephritis treatment",
    "belimumab lupus",
    "rituximab lupus",
    "voclosporin lupus nephritis",
    "anifrolumab lupus",
]

# Backwards-compatible alias for legacy imports/tests.
TRACKED_QUERIES = SLE_TRACKED_QUERIES


def _tracked_queries(disease_id: str = "sle") -> list[str]:
    """Return disease-scoped monitor queries from curated pubmed config."""
    if disease_id == "sle":
        return list(SLE_TRACKED_QUERIES)
    from med_research.diseases.base import Disease

    disease = Disease(disease_id)
    queries = disease.config.get("PUBMED_QUERIES") or []
    if queries:
        return list(queries)
    return [f"treatment targets {disease.get_display_name()}"]


def _entity_query_suffix(disease_id: str = "sle") -> str:
    """Short disease label for drug/gene evidence snapshot queries."""
    if disease_id == "sle":
        return "lupus"
    from med_research.diseases.base import Disease

    disease = Disease(disease_id)
    return disease.profile.name.split("(")[0].strip().lower()


# Load tracked drugs/genes from repurposing candidates
def _load_tracked_entities() -> tuple:
    """Load drugs and genes from repurposing candidates and knowledge graph."""
    drugs = set()
    genes = set()
    try:
        candidates_path = Path("drug_repurposing/data/candidates.json")
        if candidates_path.exists():
            data = json.loads(candidates_path.read_text(encoding="utf-8"))
            for c in data.get("repurposing_candidates", []):
                if c.get("drug_name"):
                    drugs.add((c.get("drug_name") or "").split("(")[0].strip())
                if c.get("gene_name"):
                    genes.add(c["gene_name"])
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as exc:
        logger.debug("Could not load tracked drugs from candidates: %s", exc)

    try:
        gene_data = config_load_genes()
        for g in gene_data.get("genes", []):
            if g.get("name"):
                genes.add(g["name"])
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as exc:
        logger.debug("Could not load tracked genes from knowledge graph: %s", exc)

    return sorted(drugs), sorted(genes)


# ── Helpers ──────────────────────────────────────────────────────────────


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return cast(dict, json.load(f))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _hash_results(results: list) -> str:
    """Hash a list of dicts for quick comparison."""
    sorted_data = json.dumps(
        sorted(results, key=lambda x: x.get("id", x.get("title", ""))),
        sort_keys=True,
    )
    return hashlib.sha256(sorted_data.encode()).hexdigest()[:16]


# ── Snapshot Engine ──────────────────────────────────────────────────────


def take_snapshot(
    sources: list | None = None,
    max_per_query: int = 10,
    disease_id: str = "sle",
    progress_callback: StandardProgress | None = None,
) -> dict:
    """Take a new evidence snapshot for all tracked entities.

    Args:
        sources: Source types to query.
        max_per_query: Max results per query/source.
        disease_id: Disease whose curated inputs gate monitor readiness.

    Returns:
        Snapshot dict with timestamp, queries, and results.
    """
    from med_research.diseases.coverage import module_coverage

    global last_coverage
    coverage = module_coverage(disease_id, "evidence_monitor", ("genes", "pubmed_queries"))
    last_coverage = coverage
    if not coverage.is_runnable:
        _tick(progress_callback, "snapshot blocked", 1, 1)
        return {
            "snapshot_id": "",
            "timestamp": iso_utc(),
            "coverage": coverage.to_dict(),
            "status": "blocked",
            "queries": {},
            "drugs": {},
            "genes": {},
        }

    if sources is None:
        sources = ["pubmed", "preprints", "clinical_trials"]

    tracked_queries = _tracked_queries(disease_id)
    entity_suffix = _entity_query_suffix(disease_id)
    drugs, genes = _load_tracked_entities()
    timestamp = utc_now()
    snapshot_id = timestamp.strftime("%Y%m%d_%H%M%S")

    logger.info(f"\n📸 Taking snapshot: {snapshot_id}")
    logger.info(f"   Disease: {disease_id}")
    logger.info(
        f"   Tracking: {len(tracked_queries)} queries, {len(drugs)} drugs, {len(genes)} genes"
    )
    logger.info(f"   Sources: {', '.join(sources)}\n")

    queries_data = {}

    # Snapshot tracked queries
    for i, query in enumerate(tracked_queries, 1):
        logger.info(f'  [{i}/{len(tracked_queries)}] Query: "{query}"')
        _tick(progress_callback, "snapshotting queries", i, len(tracked_queries))
        evidence = gather_evidence(
            query,
            sources=sources,
            max_per_source=max_per_query,
            use_cache=True,
        )
        queries_data[query] = {
            "results": evidence["all_results"],
            "total": evidence["total_results"],
            "hash": _hash_results(evidence["all_results"]),
        }

    # Snapshot top drugs
    logger.info(f"\n  Snapshotting {len(drugs)} drugs...")
    drug_data = {}
    for i, drug in enumerate(drugs[:25], 1):  # Cap at 25 to avoid excessive API calls
        query = f"{drug} {entity_suffix}"
        logger.info(f"    💊 {drug}")
        _tick(progress_callback, "snapshotting drugs", i, len(drugs[:25]))
        evidence = gather_evidence(
            query,
            sources=["pubmed", "clinical_trials"],
            max_per_source=5,
            use_cache=True,
        )
        drug_data[drug] = {
            "results": evidence["all_results"],
            "total": evidence["total_results"],
            "hash": _hash_results(evidence["all_results"]),
        }

    # Snapshot top genes
    logger.info(f"\n  Snapshotting {len(genes)} genes...")
    gene_data = {}
    for i, gene in enumerate(genes[:25], 1):
        query = f"{gene} {entity_suffix}"
        logger.info(f"    🧬 {gene}")
        _tick(progress_callback, "snapshotting genes", i, len(genes[:25]))
        evidence = gather_evidence(
            query,
            sources=["pubmed", "clinical_trials"],
            max_per_source=5,
            use_cache=True,
        )
        gene_data[gene] = {
            "results": evidence["all_results"],
            "total": evidence["total_results"],
            "hash": _hash_results(evidence["all_results"]),
        }

    snapshot = {
        "snapshot_id": snapshot_id,
        "timestamp": timestamp.isoformat(),
        "tracked_queries": tracked_queries,
        "disease_id": disease_id,
        "tracked_drugs": drugs,
        "tracked_genes": genes,
        "sources": sources,
        "queries": queries_data,
        "drugs": drug_data,
        "genes": gene_data,
        "coverage": last_coverage.to_dict(),
        "status": "limited_coverage" if last_coverage.level == "partial" else "ready",
    }

    # Save snapshot
    path = SNAPSHOTS_DIR / f"snapshot_{snapshot_id}.json"
    save_json(path, snapshot)

    logger.info(f"\n✅ Snapshot saved: {path.name}")
    logger.info(
        f"   Queries: {len(queries_data)} · Drugs: {len(drug_data)} · Genes: {len(gene_data)}"
    )

    _tick(progress_callback, "snapshot complete", 1, 1)
    return snapshot


# ── Diff Engine ──────────────────────────────────────────────────────────


def compare_snapshots(prev: dict, curr: dict) -> dict:
    """Compare two snapshots and generate a diff with alerts.

    Args:
        prev: Previous snapshot dict.
        curr: Current snapshot dict.

    Returns:
        Diff dict with changes and alerts.
    """
    alerts = []
    changes: dict[str, Any] = {
        "new_queries": [],
        "changed_queries": [],
        "new_drugs": [],
        "changed_drugs": [],
        "new_genes": [],
        "changed_genes": [],
    }

    # Snapshots written before W5-G1 store naive local timestamps; normalize
    # both sides so old and new files still compare.
    prev_time = as_utc(datetime.fromisoformat(prev["timestamp"]))
    curr_time = as_utc(datetime.fromisoformat(curr["timestamp"]))
    hours_elapsed = (curr_time - prev_time).total_seconds() / 3600

    # Compare queries (use snapshot's own tracked query list, not global)
    tracked_queries = curr.get("tracked_queries", prev.get("tracked_queries", []))
    for query in tracked_queries:
        prev_data = prev["queries"].get(query, {})
        curr_data = curr["queries"].get(query, {})
        prev_hash = prev_data.get("hash", "")
        curr_hash = curr_data.get("hash", "")

        if prev_hash != curr_hash:
            changes["changed_queries"].append(query)
            new_items = _find_new_items(
                prev_data.get("results", []),
                curr_data.get("results", []),
            )
            if new_items:
                alerts.append(
                    {
                        "type": "new_publication",
                        "entity": query,
                        "entity_type": "query",
                        "new_count": len(new_items),
                        "new_items": new_items[:5],
                        "severity": "medium" if len(new_items) > 2 else "low",
                    }
                )

    # Compare drugs
    tracked_drugs = curr.get(
        "tracked_drugs", prev.get("tracked_drugs", list(curr.get("drugs", {}).keys()))
    )
    prev_drugs = prev.get("drugs", {})
    curr_drugs = curr.get("drugs", {})
    for drug in tracked_drugs[:25]:
        prev_data = prev_drugs.get(drug, {})
        curr_data = curr_drugs.get(drug, {})
        if not prev_data:
            changes["new_drugs"].append(drug)
        elif prev_data.get("hash") != curr_data.get("hash"):
            changes["changed_drugs"].append(drug)
            new_items = _find_new_items(
                prev_data.get("results", []),
                curr_data.get("results", []),
            )
            if new_items:
                alerts.append(
                    {
                        "type": "new_drug_evidence",
                        "entity": drug,
                        "entity_type": "drug",
                        "new_count": len(new_items),
                        "new_items": new_items[:3],
                        "severity": "high" if len(new_items) >= 3 else "medium",
                    }
                )

    # Compare genes
    tracked_genes = curr.get(
        "tracked_genes", prev.get("tracked_genes", list(curr.get("genes", {}).keys()))
    )
    prev_genes = prev.get("genes", {})
    curr_genes = curr.get("genes", {})
    for gene in tracked_genes[:25]:
        prev_data = prev_genes.get(gene, {})
        curr_data = curr_genes.get(gene, {})
        if not prev_data:
            changes["new_genes"].append(gene)
            alerts.append(
                {
                    "type": "new_gene_tracked",
                    "entity": gene,
                    "entity_type": "gene",
                    "new_count": curr_data.get("total", 0),
                    "new_items": curr_data.get("results", [])[:3],
                    "severity": "low",
                }
            )
        elif prev_data.get("hash") != curr_data.get("hash"):
            changes["changed_genes"].append(gene)
            new_items = _find_new_items(
                prev_data.get("results", []),
                curr_data.get("results", []),
            )
            if new_items:
                alerts.append(
                    {
                        "type": "new_gene_evidence",
                        "entity": gene,
                        "entity_type": "gene",
                        "new_count": len(new_items),
                        "new_items": new_items[:3],
                        "severity": "low",
                    }
                )

    # Sort alerts by severity
    severity_order = {"high": 0, "medium": 1, "low": 2}
    alerts.sort(key=lambda a: severity_order.get(a["severity"], 3))

    total_changes = (
        len(changes["new_queries"])
        + len(changes["changed_queries"])
        + len(changes["new_drugs"])
        + len(changes["changed_drugs"])
        + len(changes["new_genes"])
        + len(changes["changed_genes"])
    )

    return {
        "prev_snapshot": prev["snapshot_id"],
        "curr_snapshot": curr["snapshot_id"],
        "prev_timestamp": prev["timestamp"],
        "curr_timestamp": curr["timestamp"],
        "hours_elapsed": round(hours_elapsed, 1),
        "total_changes": total_changes,
        "alerts": alerts,
        "changes": changes,
        "generated_at": iso_utc(),
    }


def _find_new_items(prev_results: list, curr_results: list) -> list:
    """Find items in curr_results not present in prev_results."""
    prev_ids = {r.get("id", r.get("title", "")) for r in prev_results}
    new_items = []
    for r in curr_results:
        rid = r.get("id", r.get("title", ""))
        if rid not in prev_ids:
            new_items.append(
                {
                    "title": r.get("title", "")[:120],
                    "source_type": r.get("source_type", ""),
                    "year": r.get("year", ""),
                    "url": r.get("url", ""),
                    "id": rid,
                }
            )
    return new_items


def list_snapshots() -> list:
    """List all snapshot files sorted by time (newest first)."""
    if not SNAPSHOTS_DIR.exists():
        return []
    paths = sorted(SNAPSHOTS_DIR.glob("snapshot_*.json"), reverse=True)
    return paths


def load_latest_snapshots(n: int = 2) -> list:
    """Load the n most recent snapshots."""
    paths = list_snapshots()[:n]
    return [load_json(p) for p in paths]


def run_diff(disease_id: str = "sle") -> dict:
    """Run a full snapshot differencing workflow.

    Takes a new snapshot and compares against the most recent one.
    """
    snapshots = load_latest_snapshots(1)
    if not snapshots:
        logger.info("⚠️  No previous snapshots found. Taking first baseline snapshot.")
        prev = take_snapshot(disease_id=disease_id)
        return {"status": "baseline", "snapshot_id": prev["snapshot_id"]}

    logger.info(f"📸 Comparing against snapshot: {snapshots[0]['snapshot_id']}")
    prev = snapshots[0]
    curr = take_snapshot(disease_id=disease_id)

    logger.info("\n🔍 Computing diff...")
    diff = compare_snapshots(prev, curr)

    # Save diff
    diff_path = DATA_DIR / f"diff_{curr['snapshot_id']}.json"
    save_json(diff_path, diff)

    return diff


# ── CLI ──────────────────────────────────────────────────────────────────


def print_diff_summary(diff: dict) -> None:
    """Print a formatted diff summary."""
    if diff.get("status") == "baseline":
        logger.info("\n✅ Baseline snapshot created. No diff to show.")
        return

    logger.info("\n" + "=" * 75)
    logger.info("📡 CONTINUOUS EVIDENCE MONITOR — Diff Report")
    logger.info("=" * 75)

    logger.info(f"\n  Previous: {diff['prev_snapshot']} ({diff['prev_timestamp'][:19]})")
    logger.info(f"  Current:  {diff['curr_snapshot']} ({diff['curr_timestamp'][:19]})")
    logger.info(f"  Elapsed:  {diff['hours_elapsed']:.1f} hours")

    changes = diff["changes"]
    logger.info("\n  📊 Changes:")
    if changes["changed_queries"]:
        logger.info(f"    Changed queries: {len(changes['changed_queries'])}")
    if changes["changed_drugs"]:
        logger.info(f"    Changed drugs:   {len(changes['changed_drugs'])}")
        if changes["changed_drugs"]:
            logger.info(f"      → {', '.join(changes['changed_drugs'][:8])}")
    if changes["changed_genes"]:
        logger.info(f"    Changed genes:   {len(changes['changed_genes'])}")

    alerts = diff.get("alerts", [])
    logger.info(f"\n  🚨 Alerts: {len(alerts)}")
    high = [a for a in alerts if a["severity"] == "high"]
    med = [a for a in alerts if a["severity"] == "medium"]
    low = [a for a in alerts if a["severity"] == "low"]
    logger.info(f"    🔴 High:   {len(high)}")
    logger.info(f"    🟡 Medium: {len(med)}")
    logger.info(f"    🟢 Low:    {len(low)}")

    if alerts:
        logger.info("\n  📋 Alert Details:")
        for a in alerts[:10]:
            icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(a["severity"], "⚪")
            logger.info(
                f"  {icon} [{a['severity'].upper():7s}] {a['entity']:30s} "
                f"({a['new_count']} new {a['type']})"
            )


def main():
    parser = argparse.ArgumentParser(
        description="Continuous Evidence Monitor — Track new publications & trial updates"
    )
    parser.add_argument("--snapshot", action="store_true", help="Take a new evidence snapshot")
    parser.add_argument("--diff", action="store_true", help="Compare latest 2 snapshots")
    parser.add_argument("--list", action="store_true", help="List available snapshots")
    parser.add_argument("--export-html", action="store_true", help="Generate HTML diff report")
    parser.add_argument(
        "--sources",
        type=str,
        default="pubmed,preprints,clinical_trials",
        help="Comma-separated sources for snapshot",
    )
    parser.add_argument("--max", type=int, default=10, help="Max results per query (default: 10)")

    args = parser.parse_args()

    if args.list:
        snapshots = list_snapshots()
        logger.info(f"\n📂 Available snapshots ({len(snapshots)}):")
        for p in snapshots[:20]:
            logger.info(f"  {p.name}")
        return

    if args.diff or args.export_html:
        sources = [s.strip() for s in args.sources.split(",")]
        snapshots = load_latest_snapshots(2)

        if len(snapshots) < 2:
            logger.warning("⚠️  Need at least 2 snapshots. Taking baseline + new snapshot.")
            logger.info("   This may take a few minutes...")
            prev = take_snapshot(
                sources=sources, max_per_query=args.max, progress_callback=cli_progress
            )
            rate_limited_sleep(2)
            curr = take_snapshot(
                sources=sources, max_per_query=args.max, progress_callback=cli_progress
            )
        else:
            prev, curr = snapshots

        diff = compare_snapshots(prev, curr)
        print_diff_summary(diff)

        if args.export_html:
            from med_research.pipeline.evidence.monitor_report import generate_html_report
            from med_research.pipeline.provenance import build_provenance

            provenance = build_provenance(
                disease_id="query",
                module="evidence_monitor",
                sources=sources,
                cache_or_live="cache",
            )
            generate_html_report(diff, prev, curr, provenance=provenance)
            logger.info("\n✅ HTML report generated: evidence_monitor/report.html")
        return

    if args.snapshot:
        sources = [s.strip() for s in args.sources.split(",")]
        take_snapshot(sources=sources, max_per_query=args.max, progress_callback=cli_progress)
        return

    # Default: take snapshot
    sources = [s.strip() for s in args.sources.split(",")]
    take_snapshot(sources=sources, max_per_query=args.max, progress_callback=cli_progress)


if __name__ == "__main__":
    import sys

    from med_research.cli import main as cli_main

    sys.exit(cli_main() or 0)
