"""System API router — health checks, platform stats, disease registry."""

import logging
from pathlib import Path
from typing import Annotated, Any, cast

import redis
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from med_research import __version__
from med_research.diseases.base import Disease
from med_research.diseases.identifiers import CI_VALIDATED_DISEASES
from med_research.pipeline.gateway import pipeline_gateway
from med_research.timeutil import iso_utc
from med_research.web.config import (
    CELERY_BROKER_URL,
    WORKSPACE_DB_PATH,
    parse_demo_snapshot_manifest,
    parse_demo_snapshot_path,
)
from med_research.web.demo_mode import is_demo_mode
from med_research.web.demo_snapshot import DemoSnapshotValidationError, validate_demo_snapshot
from med_research.web.dependencies import (
    get_candidates,
    get_kg_drugs,
    get_kg_genes,
    get_kg_pathways,
    get_knowledge_graph,
)
from med_research.web.disease_params import resolve_optional_query_disease
from med_research.web.models import (
    CoverageSummary,
    DemoModeMetadata,
    DiseaseInfo,
    DiseasesResponse,
    HealthResponse,
    PipelineModulesResponse,
    PlatformStats,
    ReadyResponse,
)

router = APIRouter(tags=["System"])
logger = logging.getLogger(__name__)


@router.get("/api/health", response_model=HealthResponse)
async def health() -> dict[str, Any]:
    """Health check endpoint."""
    return {
        "status": "ok",
        "version": __version__,
        "timestamp": iso_utc(),
    }


def _check_redis() -> dict[str, str]:
    try:
        client = redis.Redis.from_url(
            CELERY_BROKER_URL,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        client.ping()
        return {"status": "ok"}
    except (redis.RedisError, OSError, ConnectionError) as exc:
        logger.warning("Readiness Redis check failed: %s", exc)
        return {"status": "error", "detail": "redis unavailable"}


def _check_celery() -> dict[str, str]:
    try:
        from med_research.web.tasks.analysis_tasks import celery_app

        conn = celery_app.connection()
        conn.ensure_connection(max_retries=1, timeout=1.0)
        conn.release()
        return {"status": "ok"}
    except Exception as exc:
        logger.warning("Readiness Celery check failed: %s", exc)
        return {"status": "error", "detail": "celery unavailable"}


def _check_workspace_db() -> dict[str, str]:
    db_path = Path(WORKSPACE_DB_PATH)
    if not db_path.exists():
        return {"status": "degraded", "detail": f"Database not found at {db_path}"}
    if not db_path.is_file():
        return {"status": "error", "detail": f"Workspace path is not a file: {db_path}"}
    try:
        db_path.stat()
        return {"status": "ok"}
    except OSError as exc:
        logger.warning("Readiness workspace DB check failed: %s", exc)
        return {"status": "error", "detail": "workspace database unreadable"}


def _check_knowledge_graph() -> dict[str, str]:
    try:
        graph = get_knowledge_graph()
        if graph.number_of_nodes() == 0:
            return {"status": "degraded", "detail": "Knowledge graph has no nodes"}
        return {"status": "ok"}
    except Exception as exc:
        logger.warning("Readiness KG check failed: %s", exc)
        return {"status": "error", "detail": "knowledge graph unavailable"}


@router.get("/api/demo_mode", response_model=DemoModeMetadata)
async def demo_mode_metadata() -> DemoModeMetadata:
    """Public metadata describing the current demo boundary.

    This endpoint is read-only and intentionally does not expose operator secrets,
    feature flags, or deployment internals.
    """
    import os as _os

    demo = is_demo_mode()
    snapshot_path = parse_demo_snapshot_path()
    return DemoModeMetadata(
        demo_mode=demo,
        snapshot_path=(_os.environ.get("DEMO_SNAPSHOT_PATH", str(snapshot_path)) if demo else ""),
        snapshot_version=_os.environ.get("DEMO_SNAPSHOT_VERSION", "") if demo else "",
    )


@router.get("/api/ready", response_model=ReadyResponse)
async def ready() -> JSONResponse | dict[str, Any]:
    """Readiness probe — verifies Redis, Celery, workspace DB, and KG preload.

    When the process is running in demo mode, the response also carries a small
    ``demo`` block with snapshot lineage and the supported demo disease IDs, and
    skips the self-hosted dependency probes the demo image does not ship.
    """
    import os as _os

    if is_demo_mode():
        database_path = parse_demo_snapshot_path()
        manifest_path = parse_demo_snapshot_manifest()
        try:
            snapshot = validate_demo_snapshot(database_path, manifest_path)
            manifest = snapshot.manifest
            components = {
                "snapshot": {"status": "ok"},
            }
            demo_fields: dict[str, Any] = {
                "demo_mode": True,
                "snapshot_version": manifest["snapshot_version"],
                "dataset_date": manifest.get("generated_at", ""),
                "supported_disease_ids": manifest.get("supported_disease_ids", []),
            }
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ok",
                    "version": __version__,
                    "timestamp": iso_utc(),
                    "components": components,
                    "demo": demo_fields,
                },
            )
        except DemoSnapshotValidationError as exc:
            logger.warning("Demo snapshot readiness check failed: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "error",
                    "version": __version__,
                    "timestamp": iso_utc(),
                    "components": {
                        "snapshot": {"status": "error", "detail": "Demo snapshot validation failed"}
                    },
                    "demo": {
                        "demo_mode": True,
                        "snapshot_version": _os.environ.get("DEMO_SNAPSHOT_VERSION", ""),
                    },
                },
            )

    components = {
        "redis": _check_redis(),
        "celery": _check_celery(),
        "workspace_db": _check_workspace_db(),
        "knowledge_graph": _check_knowledge_graph(),
    }
    overall = "ok"
    if any(component["status"] == "error" for component in components.values()):
        overall = "error"
    elif any(component["status"] == "degraded" for component in components.values()):
        overall = "degraded"

    payload = {
        "status": overall,
        "version": __version__,
        "timestamp": iso_utc(),
        "components": components,
    }
    status_code = 200 if overall == "ok" else 503
    # Always report demo state so clients can branch on one field.
    payload["demo"] = {"demo_mode": False}

    return JSONResponse(status_code=status_code, content=payload)


_DISEASE_REGISTRY_CACHE: dict[str, Any] = {"time": 0.0, "response": None}


def invalidate_system_disease_cache() -> None:
    _DISEASE_REGISTRY_CACHE["time"] = 0.0
    _DISEASE_REGISTRY_CACHE["response"] = None


@router.get("/api/system/diseases", response_model=DiseasesResponse)
async def disease_registry() -> DiseasesResponse:
    """List all available diseases (cached with short TTL).

    Scans the diseases/ tree and caches the result for 60s so diseases scaffolded via
    ``med-research disease add`` appear promptly without re-scanning thousands of files per request.
    """
    import json
    import time

    now = time.time()
    if _DISEASE_REGISTRY_CACHE["response"] is not None and (
        now - _DISEASE_REGISTRY_CACHE["time"] < 60.0
    ):
        return cast(DiseasesResponse, _DISEASE_REGISTRY_CACHE["response"])

    from med_research.diseases.base import Disease
    from med_research.diseases.context import (
        _counts_from_status_report,
        _curation_state_from_status_report,
        _gaps_from_status_report,
        _registry_by_id,
        _tier_from_status_report,
    )
    from med_research.diseases.coverage import coverage_for_disease
    from med_research.diseases.coverage_report import DEFAULT_MODULE_INPUTS
    from med_research.diseases.curation_tiers import CURATION_TIER_LABELS, display_curation_tier
    from med_research.diseases.scaffold import sanitize_id
    from med_research.exceptions import DataValidationError

    catalog = pipeline_gateway.catalog()
    coverage_module_ids = {entry["coverage_module"]: entry["module_id"] for entry in catalog}
    registry_index = _registry_by_id()
    tier_index = _tier_from_status_report()
    curation_state_index = _curation_state_from_status_report()
    gap_index = _gaps_from_status_report()
    counts_index = _counts_from_status_report()

    default_blocked_modules = {
        module: {
            "disease_id": "",
            "module": module,
            "level": "unsupported",
            "status": "blocked",
            "curated_inputs": ["profile", "genes", "drugs", "pathways", "relationships"],
            "missing_inputs": ["profile", "genes", "drugs", "pathways", "relationships"],
            "inferred_inputs": [],
            "warnings": [],
            "limitations": [
                "Core disease data is incomplete; run disease scaffolding or refresh before analysis."
            ],
        }
        for module in DEFAULT_MODULE_INPUTS
    }

    core_diseases = CI_VALIDATED_DISEASES
    diseases = []

    for disease_id in Disease.list_all():
        reg = registry_index.get(sanitize_id(disease_id), {})
        if disease_id not in core_diseases:
            precomputed = counts_index.get(disease_id)
            name = reg.get("name") or reg.get("label") or disease_id.replace("_", " ").title()
            g_cnt = precomputed.get("genes", 0) if precomputed else 0
            d_cnt = precomputed.get("drugs", 0) if precomputed else 0
            p_cnt = precomputed.get("pathways", 0) if precomputed else 0
            t_val = tier_index.get(disease_id, "blocked")
            display_tier = display_curation_tier(
                t_val, disease_id, curation_state_index.get(disease_id)
            )
            g_val = gap_index.get(disease_id, [])

            mod_cov = {
                m: {**data, "disease_id": disease_id} for m, data in default_blocked_modules.items()
            }
            core_cov_dict = {
                "disease_id": disease_id,
                "module": "core",
                "level": "unsupported",
                "status": "blocked",
                "curated_inputs": ["profile", "genes", "drugs", "pathways", "relationships"],
                "missing_inputs": ["profile", "genes", "drugs", "pathways", "relationships"],
                "inferred_inputs": [],
                "warnings": [],
                "limitations": [
                    "Core disease data is incomplete; run disease scaffolding or refresh before analysis."
                ],
            }

            diseases.append(
                DiseaseInfo(
                    id=disease_id,
                    name=name,
                    description=reg.get("description", ""),
                    prevalence=reg.get("prevalence", ""),
                    genes=g_cnt,
                    drugs=d_cnt,
                    pathways=p_cnt,
                    mondo_curie=reg.get("mondo_id"),
                    efo_id=reg.get("efo_id"),
                    readiness_tier=t_val,
                    curation_tier=display_tier,
                    tier_label=CURATION_TIER_LABELS.get(display_tier, display_tier),
                    config_gaps=g_val,
                    coverage={
                        "core": core_cov_dict,
                        "modules": mod_cov,
                    },
                )
            )
            continue

        try:
            disease = Disease(disease_id)
            profile = disease.profile
            genes = disease.load_genes()
            drugs = disease.load_drugs()
            pathways = disease.load_pathways()
        except (
            ValueError,
            FileNotFoundError,
            KeyError,
            json.JSONDecodeError,
            OSError,
            DataValidationError,
        ):
            try:
                disease = Disease(disease_id)
                profile = disease.profile
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            genes = drugs = pathways = {"genes": [], "drugs": [], "pathways": []}

        core_cov = coverage_for_disease(disease_id)
        if core_cov.is_runnable:
            modules_cov = {
                module: pipeline_gateway.coverage(
                    coverage_module_ids[module],
                    disease_id,
                ).to_dict()
                for module in DEFAULT_MODULE_INPUTS
            }
        else:
            core_dict = core_cov.to_dict()
            modules_cov = {
                module: {
                    "disease_id": disease_id,
                    "module": module,
                    "level": "unsupported",
                    "status": "blocked",
                    "curated_inputs": [],
                    "missing_inputs": core_dict.get("missing_inputs", []),
                    "inferred_inputs": [],
                    "warnings": core_dict.get("warnings", []),
                    "limitations": core_dict.get("limitations", []),
                }
                for module in DEFAULT_MODULE_INPUTS
            }

        diseases.append(
            DiseaseInfo(
                id=disease_id,
                name=profile.name,
                description=profile.description,
                prevalence=profile.prevalence,
                genes=len(genes.get("genes", [])),
                drugs=len(drugs.get("drugs", [])),
                pathways=len(pathways.get("pathways", [])),
                mondo_curie=reg.get("mondo_id"),
                efo_id=reg.get("efo_id"),
                readiness_tier=tier_index.get(disease_id),
                curation_tier="ci_validated",
                tier_label=CURATION_TIER_LABELS["ci_validated"],
                config_gaps=gap_index.get(disease_id, []),
                coverage={
                    "core": core_cov.to_dict(),
                    "modules": modules_cov,
                },
            )
        )
    diseases.sort(key=lambda d: d.id)
    resp = DiseasesResponse(count=len(diseases), diseases=diseases)
    _DISEASE_REGISTRY_CACHE["time"] = now
    _DISEASE_REGISTRY_CACHE["response"] = resp
    return resp


@router.get("/api/system/corpus-status")
async def corpus_status(
    tier: str | None = Query(
        None,
        description="Optional tier filter (ci_validated, L3, L2, L1, L0, scaffold, blocked)",
    ),
    gap: str | None = Query(None, description="Optional config gap filter"),
    curation: str | None = Query(
        None, description="Optional curation-state filter (curated, generated, unknown)"
    ),
    search: str | None = Query(None, description="Search by disease ID or name"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    sort_by: str = Query("curation_tier", description="Sort field"),
    sort_desc: bool = Query(False, description="Sort descending"),
) -> dict[str, Any]:
    """Return corpus readiness tier aggregate and filterable disease completeness from the batch report."""
    from med_research.diseases.corpus_status import DEFAULT_STATUS_PATH, load_status_report
    from med_research.diseases.curation_tiers import (
        CURATION_TIER_DEFINITIONS,
        CURATION_TIER_LABELS,
        display_curation_tier,
    )

    report = load_status_report(DEFAULT_STATUS_PATH)
    if not report:
        from med_research.diseases.corpus_status import build_corpus_status

        report = build_corpus_status(limit=50, include_symptom_source=False)
    aggregate = report.get("aggregate", {})
    gap_counts: dict[str, int] = {}
    curation_counts: dict[str, int] = {"curated": 0, "generated": 0, "unknown": 0}
    curation_tier_counts: dict[str, int] = {}
    # Copy rows: the display-tier fields must not mutate a cached report.
    per_disease = [dict(row) for row in report.get("per_disease", [])]
    for row in per_disease:
        for g in row.get("config_gaps", []):
            gap_counts[g] = gap_counts.get(g, 0) + 1
        state = str(row.get("curation_state") or "unknown")
        curation_counts[state] = curation_counts.get(state, 0) + 1

        readiness = str(row.get("tier") or "blocked")
        # Shared with the disease picker: an auto-generated partial module is a
        # scaffold, not a curated L1.
        display_tier = display_curation_tier(readiness, str(row.get("disease_id") or ""), state)
        row["curation_tier"] = display_tier
        row["tier_label"] = CURATION_TIER_LABELS.get(display_tier, display_tier)
        row["tier_definition"] = CURATION_TIER_DEFINITIONS.get(display_tier, "")
        row["ci_validated"] = str(row.get("disease_id") or "") in CI_VALIDATED_DISEASES
        curation_tier_counts[display_tier] = curation_tier_counts.get(display_tier, 0) + 1
    top_gaps = sorted(gap_counts.items(), key=lambda item: item[1], reverse=True)[:10]

    filtered = per_disease
    if tier:
        target_tier = tier.strip().lower()
        # Match the formal display tier and the underlying readiness tier so a
        # CI-validated L3 module still appears under L3 as well as ci_validated.
        filtered = [
            r
            for r in filtered
            if target_tier
            in (str(r.get("curation_tier", "")).lower(), str(r.get("tier", "")).lower())
        ]
    if gap:
        target_gap = gap.strip()
        filtered = [r for r in filtered if target_gap in r.get("config_gaps", [])]
    if curation:
        target_curation = curation.strip().lower()
        filtered = [
            r
            for r in filtered
            if str(r.get("curation_state") or "unknown").lower() == target_curation
        ]
    if search:
        s = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if s in str(r.get("disease_id", "")).lower() or s in str(r.get("name", "")).lower()
        ]

    # Sort
    valid_sort_keys = {
        "disease_id",
        "name",
        "tier",
        "curation_tier",
        "gene_count",
        "drug_count",
        "pathway_count",
        "symptom_count",
    }
    key = sort_by if sort_by in valid_sort_keys else "curation_tier"

    # Default sort puts inspectable curated/reference modules first while
    # keeping scaffolds visible and honestly labelled.
    tier_priority = {
        "ci_validated": 0,
        "L3": 1,
        "L2": 2,
        "L1": 3,
        "L0": 4,
        "scaffold": 5,
        "blocked": 6,
    }

    def get_sort_val(item: dict[str, Any]) -> Any:
        if key == "curation_tier":
            display = str(item.get("curation_tier") or "")
            return (tier_priority.get(display, 99), str(item.get("disease_id") or ""))
        val = item.get(key)
        if val is None:
            return "" if isinstance(key, str) else 0
        return val

    filtered.sort(key=get_sort_val, reverse=sort_desc)
    total_matching = len(filtered)
    paginated = filtered[offset : offset + limit]

    return {
        "aggregate": aggregate,
        "curation_counts": dict(sorted(curation_counts.items())),
        "curation_tier_counts": dict(sorted(curation_tier_counts.items())),
        "tier_legend": [
            {
                "tier": name,
                "label": label,
                "definition": CURATION_TIER_DEFINITIONS.get(name, ""),
            }
            for name, label in CURATION_TIER_LABELS.items()
        ],
        "top_config_gaps": [{"field": k, "count": v} for k, v in top_gaps],
        "report_path": str(DEFAULT_STATUS_PATH),
        "total_matching": total_matching,
        "limit": limit,
        "offset": offset,
        "diseases": paginated,
    }


@router.get("/api/system/evidence-coverage")
async def evidence_coverage(
    disease: Annotated[
        list[str] | None, Query(description="Disease id to measure directly (repeatable)")
    ] = None,
    tier: Annotated[
        str | None, Query(description="Optional tier filter over the corpus sample")
    ] = None,
    search: Annotated[str | None, Query(description="Search by disease ID or name")] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Measure recorded evidence coverage for the diseases currently on screen.

    The corpus table is backed by a bounded sample report, so this endpoint never
    claims a full-corpus measurement. Coverage is computed only for the requested
    page (a few milliseconds per module) and is always fresh; a row the caller did
    not ask for is reported as unmeasured rather than as zero coverage.
    """
    from med_research.diseases.corpus_status import DEFAULT_STATUS_PATH, load_status_report
    from med_research.diseases.evidence_coverage import build_evidence_coverage_report

    if disease:
        selected = [item for item in dict.fromkeys(disease) if item]
        report = build_evidence_coverage_report(disease_ids=selected)
        return {
            "report": report,
            "sample": {
                "source": "explicit",
                "total_matching": len(selected),
                "limit": len(selected),
                "offset": 0,
                "population_modules": report["scope"]["population_modules"],
            },
        }

    cached = load_status_report(DEFAULT_STATUS_PATH)
    per_disease = cached.get("per_disease", []) if cached else []
    rows = [row for row in per_disease if isinstance(row, dict) and row.get("disease_id")]
    if tier:
        target = tier.strip().lower()
        rows = [row for row in rows if str(row.get("tier", "")).lower() == target]
    if search:
        needle = search.strip().lower()
        rows = [
            row
            for row in rows
            if needle in str(row.get("disease_id", "")).lower()
            or needle in str(row.get("name", "")).lower()
        ]
    rows.sort(key=lambda row: str(row.get("disease_id", "")))
    page = rows[offset : offset + limit]
    selected = [str(row["disease_id"]) for row in page]
    report = build_evidence_coverage_report(disease_ids=selected)
    return {
        "report": report,
        "sample": {
            "source": "data/reports/disease_batch_status.json",
            "total_matching": len(rows),
            "sample_rows": len(per_disease),
            "measured": len(selected),
            "limit": limit,
            "offset": offset,
            "population_modules": report["scope"]["population_modules"],
        },
    }


ResolvedDisease = Annotated[str, Depends(resolve_optional_query_disease)]


@router.get("/api/system/modules", response_model=PipelineModulesResponse)
async def pipeline_modules(
    disease: ResolvedDisease,
) -> dict[str, Any]:
    """List registered pipeline modules with per-disease coverage metadata."""
    modules = []
    for metadata in pipeline_gateway.catalog():
        coverage = pipeline_gateway.coverage(metadata["module_id"], disease)
        modules.append({**metadata, "coverage": coverage.to_dict()})

    return {
        "count": len(modules),
        "disease_id": disease,
        "modules": modules,
    }


@router.get("/api/system/cache/stats")
async def cache_stats() -> dict[str, Any]:
    """Return cache namespace statistics (auth-protected when API_KEY is set)."""
    from med_research.cache import CacheManager

    return CacheManager().stats()


@router.delete("/api/system/cache")
@router.delete("/api/system/cache/{namespace}")
async def cache_clear(namespace: str | None = None) -> dict[str, Any]:
    """Clear one cache namespace or all namespaces (auth-protected when API_KEY is set)."""
    from med_research.cache import CacheManager

    removed = CacheManager().clear(namespace=namespace)
    return {"removed": removed, "namespace": namespace}


def _disease_display_name(disease_id: str) -> str:
    try:
        return Disease(disease_id).profile.name
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return disease_id


def _coverage_summary_for_disease(disease_id: str) -> CoverageSummary:
    counts = {"full": 0, "partial": 0, "unsupported": 0}
    for metadata in pipeline_gateway.catalog():
        level = pipeline_gateway.coverage(metadata["module_id"], disease_id).level
        if level in counts:
            counts[level] += 1
    return CoverageSummary(**counts)


@router.get("/api/stats", response_model=PlatformStats)
async def platform_stats(
    disease: ResolvedDisease,
) -> dict[str, Any]:
    """Get platform statistics for a specific disease."""
    G = get_knowledge_graph(disease)
    genes = get_kg_genes(disease)
    drugs = get_kg_drugs(disease)
    pathways = get_kg_pathways(disease)
    candidates = get_candidates(disease)

    return {
        "disease_id": disease,
        "disease_name": _disease_display_name(disease),
        "kg_nodes": G.number_of_nodes(),
        "kg_edges": G.number_of_edges(),
        "genes": len(genes),
        "drugs": len(drugs),
        "pathways": len(pathways),
        "candidates": len(candidates),
        "modules": len(pipeline_gateway.catalog()),
        "diseases": len(Disease.list_all()),
        "coverage_summary": _coverage_summary_for_disease(disease).model_dump(),
    }
