"""Fetch PubChem bioactivities for the CI-validated disease modules.

Gene symbols come from the eight CI-validated disease modules
(``CI_VALIDATED_DISEASES``). Responses are cached under
``src/data/pubchem/`` (gitignored) and the emitted JSON uses the record
shape consumed by ``PubChemImportAdapter``.

The script never writes to the published biomedical store. With
``--validate-store`` the adapter bundle is imported into a throwaway
SQLite database in the system temporary directory instead.

Usage:
    python scripts/fetch_pubchem_bioactivities.py --limit 100
    python scripts/fetch_pubchem_bioactivities.py --offline --limit 100
    python scripts/fetch_pubchem_bioactivities.py --limit 100 --validate-store
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from med_research.biomed.pubchem import (  # noqa: E402
    PubChemClient,
    PubChemUnavailable,
)

DEFAULT_CACHE_DIR = ROOT / "src" / "data" / "pubchem" / "cache"
DEFAULT_OUTPUT = ROOT / "src" / "data" / "pubchem" / "pubchem_bioactivities.json"


def ci_validated_gene_symbols() -> list[str]:
    """Return the deduplicated gene symbols of the CI-validated modules."""
    import med_research.diseases as diseases_package
    from med_research.diseases.identifiers import CI_VALIDATED_DISEASES

    root = Path(diseases_package.__file__).parent
    symbols: set[str] = set()
    for disease_id in sorted(CI_VALIDATED_DISEASES):
        genes_path = root / disease_id / "data" / "genes.json"
        if not genes_path.is_file():
            continue
        payload = json.loads(genes_path.read_text(encoding="utf-8"))
        for gene in payload.get("genes", []):
            symbol = str(gene.get("id") or "").strip()
            if symbol:
                symbols.add(symbol)
    return sorted(symbols)


def validate_against_temp_store(output: Path, *, version: str) -> int:
    """Import the emitted adapter JSON into a temporary SQLite store."""
    from med_research.biomed.imports.pubchem_adapter import PubChemImportAdapter
    from med_research.biomed.imports.service import ImportService
    from med_research.biomed.models import ResourcePolicy
    from med_research.biomed.repository import BiomedicalRepository

    policy = ResourcePolicy(
        resource_name="pubchem",
        license_id="CC0-1.0",
        license_url="https://pubchem.ncbi.nlm.nih.gov/docs/terms-of-use",
        redistribution_policy="permitted",
    )
    with tempfile.TemporaryDirectory(
        prefix="nosograph-pubchem-", ignore_cleanup_errors=True
    ) as temporary:
        database_path = Path(temporary) / "pubchem-validation.sqlite3"
        repository = BiomedicalRepository(database_path)
        repository.initialize()
        bundle = PubChemImportAdapter().parse(output, policy, version=version)
        report = ImportService(repository).import_bundle(bundle, activate=True)
        snapshot = repository.get_active_snapshot("pubchem")
        if snapshot is None:
            print("Validation failed: no active pubchem snapshot", file=sys.stderr)
            return 1
        counts = report.counts
        print(
            "Validated temporary store: "
            f"{counts.entities} entities, {counts.claims} claims, "
            f"{counts.evidence} evidence records ({database_path})"
        )
        del repository
        gc.collect()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum number of bioactivity records to emit (default: 100)",
    )
    parser.add_argument(
        "--max-assays-per-gene",
        type=int,
        default=5,
        help="Maximum assays queried per gene (default: 5)",
    )
    parser.add_argument(
        "--max-cids-per-assay",
        type=int,
        default=10,
        help="Maximum active CIDs kept per assay (default: 10)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Read only from the response cache; never touch the network",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Response cache directory (default: {DEFAULT_CACHE_DIR})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Adapter JSON output path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--validate-store",
        action="store_true",
        help="Import the bundle into a temporary SQLite store and report counts",
    )
    parser.add_argument(
        "--version",
        default="pubchem-bioactivities",
        help="Snapshot version recorded by the adapter (default: pubchem-bioactivities)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    symbols = ci_validated_gene_symbols()
    if not symbols:
        print("No genes found in the CI-validated disease modules", file=sys.stderr)
        return 1
    try:
        with PubChemClient(args.cache_dir, offline=args.offline) as client:
            records = client.fetch_bioactivities(
                symbols,
                limit=args.limit,
                max_assays_per_gene=args.max_assays_per_gene,
                max_cids_per_assay=args.max_cids_per_assay,
            )
    except PubChemUnavailable as exc:
        print(f"PubChem fetch failed: {exc}", file=sys.stderr)
        return 2
    if not records:
        print("No PubChem bioactivities were fetched; nothing written", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps([record.as_record() for record in records], indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(records)} records to {args.output}")
    if args.validate_store:
        return validate_against_temp_store(args.output, version=args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
