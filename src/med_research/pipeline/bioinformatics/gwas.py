"""
Lupus GWAS Catalog Annotation

Queries the NHGRI-EBI GWAS Catalog REST API v2 for lupus-associated
(SLE) variants, maps them to genes, and cross-references findings
with the Lupus Knowledge Graph.

API: https://www.ebi.ac.uk/gwas/rest/api/v2
No API key required. The API allows 15 requests/second per IP.

Usage:
    python gwas.py                      # Full analysis
    python gwas.py --max-studies 50     # Max studies to fetch
"""

import argparse
import json
import logging
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, cast

from med_research.cache import (
    NS_GWAS,
    cache_get,
    cache_set,
    load_legacy_json,
)
from med_research.exceptions import (
    ConfigurationError,
    ExternalAPIError,
    classify_api_error,
    retry_with_backoff,
)
from med_research.pipeline.knowledge_graph.config import load_genes as config_load_genes
from med_research.pipeline.progress import StandardProgress, _tick, cli_progress
from med_research.pipeline.results import GwasResult
from med_research.rate_limiter import rate_limited_sleep

logger = logging.getLogger(__name__)

try:
    import requests

    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

DATA_DIR = Path(__file__).parent / "data"

GWAS_API = "https://www.ebi.ac.uk/gwas/rest/api/v2"


def _gwas_http_get(url: str, params: dict[str, Any], timeout: int = 30) -> "requests.Response":
    """Perform a GWAS Catalog GET request, raising on HTTP failure."""
    resp = requests.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp


# EFO term for systemic lupus erythematosus
SLE_EFO_TERMS = [
    "EFO_0002690",  # systemic lupus erythematosus
    "EFO_0005757",  # lupus nephritis
    "EFO_1000654",  # systemic lupus erythematosus (child term)
]

# Common SLE search terms
SLE_SEARCH_TERMS = [
    "systemic lupus erythematosus",
    "lupus erythematosus",
    "lupus nephritis",
    "SLE",
]


def disease_search_terms(disease_id: str = "sle") -> list:
    """Resolve GWAS Catalog search terms for a disease.

    Prefers the disease module's ``GWAS_SEARCH_TERMS`` config (see
    ``diseases/<id>/config.py``), falls back to the disease's display name,
    and finally to the disease profile name. Returns a list of trait strings.
    """
    try:
        from med_research.diseases.base import Disease

        terms = Disease(disease_id).get_gwas_search_terms()
    except ValueError:
        # Unknown diseases are invalid input, never an excuse to query SLE.
        return []
    except ConfigurationError as exc:
        logger.info(f"   ⚠️  Disease config error for {disease_id}: {exc}")
        terms = []
    except (AttributeError, KeyError, TypeError, OSError) as exc:
        logger.info(f"   ⚠️  Disease config error for {disease_id}: {exc}")
        terms = []
    if terms:
        return list(terms)
    return []


def gwas_cache_path(disease_id: str = "sle") -> Path:
    """Per-disease GWAS cache path, honoring the legacy SLE cache file."""
    path = DATA_DIR / f"gwas_cache_{disease_id}.json"
    if disease_id == "sle" and not path.exists():
        legacy = DATA_DIR / "gwas_cache.json"
        if legacy.exists():
            return legacy
    return path


def _normalize_study(row: dict) -> dict:
    """Stable study shape for the rest of the pipeline (v1-compatible key names)."""
    traits = [
        str(trait.get("efo_id"))
        for trait in row.get("efo_traits") or []
        if isinstance(trait, dict) and trait.get("efo_id")
    ]
    pubmed = row.get("pubmed_id")
    return {
        "accessionId": row.get("accession_id", ""),
        "title": row.get("disease_trait") or (traits[0] if traits else "Unknown"),
        "publicationInfo": {"pubmedId": str(pubmed) if pubmed else ""},
        "diseaseTrait": row.get("disease_trait", ""),
        "efoTraitIds": traits,
        "sampleSize": row.get("initial_sample_size", ""),
    }


def search_gwas_studies(
    query: str | None = None,
    max_results: int = 100,
    disease_id: str = "sle",
    progress_callback: StandardProgress | None = None,
) -> list:
    """
    Search the GWAS Catalog for disease-associated studies.

    Uses REST API v2 (``/studies?disease_trait=``). V2 matches trait names
    exactly, so a term that is not an exact trait name contributes nothing.
    When ``query`` is omitted, uses the first term from
    :func:`disease_search_terms` for ``disease_id``.
    """
    if query is None:
        terms = disease_search_terms(disease_id)
        query = terms[0] if terms else ""
    if not query:
        logger.info("   ⚠️  No GWAS search terms configured; skipping catalog query")
        return []
    if not REQUESTS_AVAILABLE:
        logger.info("❌ requests required. Install: pip install requests")
        return []

    studies: list[Any] = []
    page = 0

    def _fetch_page(page_number: int) -> Any:
        return _gwas_http_get(
            f"{GWAS_API}/studies",
            {"disease_trait": query, "page": page_number, "size": 50},
            timeout=30,
        )

    logger.info(f"\n🔄 Searching GWAS Catalog for: {query}")

    while len(studies) < max_results:
        try:
            resp = retry_with_backoff(lambda: _fetch_page(page), source="GWAS search")
            data = resp.json()

            page_studies = (data.get("_embedded") or {}).get("studies") or []
            if not page_studies:
                break

            studies.extend(_normalize_study(row) for row in page_studies)
            page += 1
            _tick(
                progress_callback,
                "fetching GWAS studies",
                min(len(studies), max_results),
                max_results,
            )

            total_pages = int((data.get("page") or {}).get("totalPages") or 0)
            if page >= total_pages:
                break

            # Rate limiting
            rate_limited_sleep(0.5)

        except ExternalAPIError as e:
            logger.info(f"   ⚠️  {e}")
            break
        except json.JSONDecodeError as e:
            err = classify_api_error(e, "GWAS search")
            logger.info(f"   ⚠️  {err}")
            break
        except requests.exceptions.RequestException as e:
            err = classify_api_error(e, "GWAS search")
            logger.info(f"   ⚠️  {err}")
            break

    logger.info(f"   Found {len(studies)} studies")
    return studies


def fetch_study_associations(study_accession: str) -> list:
    """Fetch top associations for a GWAS study (REST API v2).

    V2 association records already carry ``mapped_genes`` and ``locations``,
    so no separate SNP resolution is needed.
    """
    associations: list[Any] = []

    try:
        resp = retry_with_backoff(
            lambda: _gwas_http_get(
                f"{GWAS_API}/associations",
                {"accession_id": study_accession, "size": 100},
                timeout=30,
            ),
            source=f"GWAS associations for {study_accession}",
        )
        data = resp.json()
        return cast(list, (data.get("_embedded") or {}).get("associations") or [])

    except ExternalAPIError as e:
        logger.info(f"   ⚠️  {e}")
    except requests.exceptions.HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            logger.info(f"   ⚠️  No associations found for study {study_accession} (404)")
        else:
            err = classify_api_error(e, f"GWAS associations for {study_accession}")
            logger.info(f"   ⚠️  {err}")
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        err = classify_api_error(e, f"GWAS associations for {study_accession}")
        logger.info(f"   ⚠️  {err}")
    except json.JSONDecodeError as e:
        err = classify_api_error(e, f"GWAS associations for {study_accession}")
        logger.info(f"   ⚠️  {err}")
    except requests.exceptions.RequestException as e:
        err = classify_api_error(e, f"GWAS associations for {study_accession}")
        logger.info(f"   ⚠️  {err}")

    rate_limited_sleep(0.5)
    return associations


def _association_p_value(assoc: dict) -> float | None:
    """Best p-value from a v2 association record (direct value or mantissa/exponent)."""
    value = assoc.get("p_value")
    if value is not None:
        try:
            return float(value)
        except (TypeError, ValueError):
            pass
    mantissa = assoc.get("pvalue_mantissa")
    exponent = assoc.get("pvalue_exponent")
    if mantissa is not None and exponent is not None:
        try:
            return float(mantissa) * (10.0 ** int(exponent))
        except (TypeError, ValueError):
            return None
    return None


def _split_location(location: str) -> tuple[str, int]:
    """Split a v2 location string (``"6:32591896"``) into chromosome and position."""
    text = str(location or "").strip()
    if ":" not in text:
        return "", 0
    chromosome, _, position = text.partition(":")
    try:
        return chromosome, int(position)
    except ValueError:
        return chromosome, 0


def extract_gene_associations(
    studies: list,
    max_studies: int = 30,
    resolve_snps: bool = True,
    progress_callback: StandardProgress | None = None,
) -> dict:
    """
    Extract gene-level associations from GWAS Catalog v2 studies.

    V2 association records already carry ``mapped_genes`` and ``locations``,
    so genes are read directly. ``resolve_snps`` is accepted for API
    compatibility and has no effect.

    Returns:
        {
            "gene_associations": {gene_name: {studies: [...], best_p: ...}},
            "total_studies": n,
            "total_associations": n,
            "study_details": [...],
            "snp_data": [...],
        }
    """
    del resolve_snps  # v2 associations are already gene-mapped
    gene_map: defaultdict[str, dict[str, Any]] = defaultdict(lambda: {"studies": [], "best_p": 1.0})
    study_details = []
    total_associations = 0
    snp_data: list[dict[str, Any]] = []

    study_limit = min(len(studies), max_studies)
    for i, study in enumerate(studies[:max_studies]):
        _tick(progress_callback, "extracting associations", i + 1, study_limit)
        accession = study.get("accessionId", "")
        title = study.get("title", "Unknown")
        pubmed_id = study.get("publicationInfo", {}).get("pubmedId", "")

        logger.info(f"   [{i + 1}/{min(len(studies), max_studies)}] {title[:80]}...")

        raw_associations = fetch_study_associations(accession)
        if raw_associations:
            study_detail = {
                "accession": accession,
                "title": title,
                "pubmed_id": pubmed_id,
                "n_associations": len(raw_associations),
                "genes": set(),
            }

            for assoc in raw_associations:
                p_val = _association_p_value(assoc)
                for gene_name in assoc.get("mapped_genes") or []:
                    gene = str(gene_name).strip()
                    if not gene:
                        continue
                    study_detail["genes"].add(gene)
                    gene_map[gene]["studies"].append(
                        {
                            "accession": accession,
                            "title": title[:120],
                            "pubmed_id": pubmed_id,
                            "p_value": p_val,
                        }
                    )
                    if p_val is not None:
                        gene_map[gene]["best_p"] = min(gene_map[gene]["best_p"], p_val)
                for location in assoc.get("locations") or []:
                    chromosome, position = _split_location(location)
                    if chromosome and position and p_val and p_val > 0:
                        snp_data.append(
                            {
                                "association_id": assoc.get("association_id"),
                                "chromosome": chromosome,
                                "position": position,
                                "p_value": p_val,
                            }
                        )

            study_details.append({**study_detail, "genes": sorted(study_detail["genes"])})
            total_associations += len(raw_associations)
            rate_limited_sleep(0.5)  # Rate limiting between studies

    # Sort genes by study count
    gene_associations = {}
    for gene, info in sorted(gene_map.items(), key=lambda x: len(x[1]["studies"]), reverse=True):
        gene_associations[gene] = {
            "n_studies": len(info["studies"]),
            "best_p_value": info["best_p"],
            "studies": info["studies"][:5],
        }

    return {
        "gene_associations": gene_associations,
        "total_studies_analyzed": min(len(studies), max_studies),
        "total_associations": total_associations,
        "study_details": study_details,
        "snp_data": snp_data,
    }


def cross_reference_with_kg(gwas_results: dict, kg_genes: dict, disease_id: str = "sle") -> dict:
    """
    Cross-reference GWAS gene associations with the knowledge graph genes.

    Identifies:
      1. KG genes also found in GWAS (validated risk genes)
      2. GWAS genes NOT in our KG (potentially novel targets to add)
      3. KG genes NOT in GWAS results (may need more investigation)
    """
    gene_associations = gwas_results["gene_associations"]
    kg_gene_symbols = {}
    kg_gene_ids = {}
    for gene_id, info in kg_genes.items():
        entry = {
            "gene_id": gene_id,
            "name": info["name"],
            "category": info.get("category", ""),
            "odds_ratio": info.get("odds_ratio"),
            "chromosome": info.get("chromosome", ""),
        }
        kg_gene_symbols[gene_id.lower()] = entry
        kg_gene_ids[gene_id.lower()] = entry

    # Match: GWAS genes found in KG (by gene symbol OR gene ID)
    validated = {}
    for gwas_gene, gwas_info in gene_associations.items():
        key = gwas_gene.lower()
        matched = kg_gene_symbols.get(key) or kg_gene_ids.get(key)
        if matched:
            validated[gwas_gene] = {
                **matched,
                "n_gwas_studies": gwas_info["n_studies"],
                "gwas_best_p": gwas_info["best_p_value"],
                "gwas_studies": gwas_info["studies"],
            }

    # Novel: GWAS genes NOT in KG (by symbol OR gene ID)
    kg_match_keys = set(kg_gene_symbols.keys()) | set(kg_gene_ids.keys())
    novel = {}
    for gwas_gene, gwas_info in gene_associations.items():
        if gwas_gene.lower() not in kg_match_keys:
            novel[gwas_gene] = gwas_info

    # Missing: KG genes NOT in GWAS results (check by gene ID)
    gwas_lower = {g.lower() for g in gene_associations}
    missing = {}
    for gene_id, info in kg_genes.items():
        if gene_id.lower() not in gwas_lower:
            missing[gene_id] = {
                "gene_id": gene_id,
                "name": info["name"],
                "category": info.get("category", ""),
                "odds_ratio": info.get("odds_ratio"),
                "chromosome": info.get("chromosome", ""),
            }

    # Filter drug-target genes from KG before flagging as missing
    from med_research.diseases.base import Disease

    drug_target_genes = Disease(disease_id).get_drug_target_exclusions()
    missing = {k: v for k, v in missing.items() if k not in drug_target_genes}

    return {
        "validated": validated,
        "novel": novel,
        "missing": missing,
        "n_validated": len(validated),
        "n_novel": len(novel),
        "n_missing": len(missing),
    }


def analyze(gwas_results: dict, crossref: dict, kg_genes: dict) -> None:
    """Print GWAS annotation summary."""
    logger.info("\n" + "=" * 70)
    logger.info("🧬 GWAS CATALOG ANNOTATION")
    logger.info("=" * 70)

    logger.info(f"\n  Studies analyzed: {gwas_results['total_studies_analyzed']}")
    logger.info(f"  Total SNP associations: {gwas_results['total_associations']}")
    logger.info(f"  Unique genes with associations: {len(gwas_results['gene_associations'])}")

    logger.info("\n  📊 Cross-reference with Knowledge Graph:")
    logger.info(f"     ✅ Validated (GWAS + KG): {crossref['n_validated']}")
    logger.info(f"     🆕 Novel (GWAS only):    {crossref['n_novel']}")
    logger.info(f"     ❓ Missing (KG only):    {crossref['n_missing']}")

    # Validated genes
    validated = crossref.get("validated", {})
    if validated:
        logger.info("\n  🎯 KG genes validated by GWAS:")
        for gene_name, info in sorted(
            validated.items(),
            key=lambda x: x[1]["n_gwas_studies"],
            reverse=True,
        ):
            logger.info(
                f"     • {gene_name:<25} "
                f"{info['n_gwas_studies']} GWAS studies | "
                f"KG odds ratio: {info.get('odds_ratio', 'N/A')}"
            )

    # Novel genes (top 10)
    novel = crossref.get("novel", {})
    if novel:
        logger.info("\n  🆕 Top GWAS genes NOT in knowledge graph:")
        for gene_name, info in sorted(
            novel.items(),
            key=lambda x: x[1]["n_studies"],
            reverse=True,
        )[:10]:
            logger.info(
                f"     • {gene_name:<25} "
                f"{info['n_studies']} GWAS studies | "
                f"Best P={info['best_p_value']:.1e}"
            )

    # Missing genes
    missing = crossref.get("missing", {})
    if missing:
        logger.info("\n  ❓ KG genes with NO GWAS hit (may need more investigation):")
        for gene_id, info in sorted(missing.items()):
            logger.info(f"     • {info['name'][:40]:<42} ({gene_id}) — {info.get('category', '')}")


def run_gwas_analysis(
    disease_id: str = "sle",
    max_studies: int = 30,
    use_cache: bool = True,
    resolve_snps: bool = True,
    progress_callback: StandardProgress | None = None,
) -> GwasResult:
    """Run GWAS Catalog annotation for a disease (engine entry point)."""
    from med_research.diseases.coverage import module_coverage

    coverage = module_coverage(disease_id, "gwas", ("genes", "gwas_search_terms"))
    if not coverage.is_runnable:
        return {
            "coverage": coverage.to_dict(),
            "status": "blocked",
            "gwas_results": {},
            "crossref": {},
        }

    logger.info("🔄 Loading knowledge graph genes...")
    kg_genes = {}
    genes_data = config_load_genes(disease_id)
    for g in genes_data["genes"]:
        kg_genes[g["id"]] = g
    logger.info(f"   Loaded {len(kg_genes)} KG genes")

    logger.info("🔄 Searching GWAS Catalog...")
    search_terms = disease_search_terms(disease_id)
    all_studies = []
    successful_terms = 0
    for term in search_terms:
        if successful_terms >= 2:
            break
        studies = search_gwas_studies(
            term,
            max_results=max_studies // 2,
        )
        all_studies.extend(studies)
        _tick(
            progress_callback,
            "searching GWAS catalog",
            min(len(all_studies), max_studies),
            max_studies,
        )
        if studies:
            # V2 matches trait names exactly, so terms that are not exact trait
            # names return nothing; keep trying until two terms have produced
            # results (the previous behaviour queried exactly two terms).
            successful_terms += 1
        rate_limited_sleep(0.5)

    seen = set()
    unique_studies = []
    for s in all_studies:
        acc = s.get("accessionId")
        if acc and acc not in seen:
            seen.add(acc)
            unique_studies.append(s)

    logger.info(f"   Total unique studies: {len(unique_studies)}")

    all_results = None
    if use_cache:
        cached = cache_get(NS_GWAS, disease_id, use_cache=True)
        if cached is None:
            legacy = load_legacy_json(gwas_cache_path(disease_id))
            if legacy and "gwas_results" in legacy and "crossref" in legacy:
                cached = {
                    "gwas_results": legacy["gwas_results"],
                    "crossref": legacy["crossref"],
                }
                cache_set(NS_GWAS, disease_id, cached, use_cache=True)
        if cached:
            try:
                logger.info("📦 Loading GWAS results from cache...")
                _tick(progress_callback, "loading GWAS results", 1, 1)
                gwas_results = cached["gwas_results"]
                crossref = cached["crossref"]
                all_results = cached
            except KeyError:
                logger.warning("   ⚠️  Corrupt cache, re-running GWAS...")

    if all_results is None:
        logger.info("\n🔄 Extracting gene-level associations...")
        gwas_results = extract_gene_associations(
            unique_studies,
            max_studies=max_studies,
            resolve_snps=resolve_snps,
            progress_callback=progress_callback,
        )

        logger.info("\n🔄 Cross-referencing with knowledge graph...")
        crossref = cross_reference_with_kg(gwas_results, kg_genes, disease_id=disease_id)

        cache_data = {"gwas_results": gwas_results, "crossref": crossref}
        try:
            cache_set(NS_GWAS, disease_id, cache_data, use_cache=use_cache)
            logger.info("💾 Cached GWAS results (namespace=%s, key=%s)", NS_GWAS, disease_id)
        except OSError as e:
            logger.warning(f"   ⚠️  Cache write error: {e}")

    analyze(gwas_results, crossref, kg_genes)

    os.makedirs(DATA_DIR, exist_ok=True)
    output: GwasResult = {
        "coverage": coverage.to_dict(),
        "status": "ready",
        "gwas_results": {
            "gene_associations": gwas_results["gene_associations"],
            "total_studies_analyzed": gwas_results["total_studies_analyzed"],
            "total_associations": gwas_results["total_associations"],
            "study_details": gwas_results["study_details"],
            "snp_data": gwas_results.get("snp_data", []),
        },
        "crossref": crossref,
    }
    out_path = DATA_DIR / "gwas_results.json"
    out_path.write_text(
        json.dumps(output, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    logger.info(f"\n💾 Results saved to {out_path}")

    return output


def main():
    parser = argparse.ArgumentParser(description="GWAS Catalog Annotation (disease-aware)")
    parser.add_argument(
        "--max-studies",
        type=int,
        default=30,
        help="Max GWAS studies to fetch (default: 30)",
    )
    parser.add_argument("--export-html", action="store_true", help="Generate HTML report")
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Skip cache, re-fetch from GWAS Catalog",
    )
    parser.add_argument(
        "--no-snp-resolve",
        action="store_true",
        help="Skip SNP-to-gene resolution (faster but fewer genes)",
    )
    parser.add_argument("--disease", "-d", default="sle", help="Disease ID (default: sle)")
    args = parser.parse_args()

    result = run_gwas_analysis(
        disease_id=args.disease,
        max_studies=args.max_studies,
        use_cache=not args.no_cache,
        resolve_snps=not args.no_snp_resolve,
        progress_callback=cli_progress,
    )
    if result.get("status") == "blocked":
        logger.error(
            f"❌ GWAS analysis blocked for {args.disease}: "
            f"{', '.join(result['coverage'].get('missing_inputs', []))}"
        )
        return result

    if args.export_html:
        from med_research.pipeline.bioinformatics.report import generate_bioinformatics_report
        from med_research.pipeline.provenance import build_provenance

        provenance = build_provenance(
            disease_id=args.disease,
            module="bioinformatics",
            sources=["gwas_catalog"],
            cache_or_live="cache",
            scoring={"analysis": "gwas_crossref"},
        )
        report_path = generate_bioinformatics_report(
            None,
            None,
            None,
            None,
            None,
            result["gwas_results"],
            result["crossref"],
            disease_id=args.disease,
            provenance=provenance,
        )
        logger.info(f"\n✅ Report generated: {report_path}")

    return result["gwas_results"]


if __name__ == "__main__":
    import sys

    from med_research.cli import main as cli_main

    sys.exit(cli_main() or 0)
