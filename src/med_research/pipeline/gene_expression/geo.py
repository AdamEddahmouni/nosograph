"""
GEO (Gene Expression Omnibus) Data Fetcher

Queries NCBI GEO for expression datasets by disease keyword, retrieves
study metadata, and optionally downloads expression matrices.

Usage:
    from med_research.pipeline.gene_expression.geo import (
        search_geo_datasets, get_study_metadata, fetch_expression_data,
        build_consensus_signature
    )
"""

import json
import logging
from pathlib import Path
from typing import Any, Optional, cast

import requests

from med_research.cache import NS_GEO, cache_get, cache_set, load_legacy_json
from med_research.exceptions import ExternalAPIError, classify_api_error, retry_with_backoff
from med_research.rate_limiter import rate_limited_sleep

logger = logging.getLogger(__name__)
GEO_DATA_DIR = Path(__file__).parent / "data"
CACHE_DIR = GEO_DATA_DIR / "geo_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _legacy_geo_search_path(disease: str, category: str) -> Path:
    return CACHE_DIR / f"{disease}_{category}_search.json"


def _legacy_geo_study_path(accession: str) -> Path:
    return CACHE_DIR / f"study_{accession}.json"


def _legacy_geo_signature_path(disease: str, tissue_key: str) -> Path:
    return CACHE_DIR / f"signature_{disease}_{tissue_key}.json"


def _get_geo_cached(
    key: str,
    legacy_path: Path,
    use_cache: bool = True,
) -> Optional[Any]:
    cached = cache_get(NS_GEO, key, use_cache=use_cache)
    if cached is not None:
        return cached
    if not use_cache:
        return None
    legacy = load_legacy_json(legacy_path)
    if legacy is not None:
        cache_set(NS_GEO, key, legacy, use_cache=True)
    return legacy


def _set_geo_cached(key: str, data: Any, use_cache: bool = True) -> None:
    cache_set(NS_GEO, key, data, use_cache=use_cache)


def _geo_get(url: str, params: dict, timeout: int = 15) -> "requests.Response":
    """GET a GEO/Entrez endpoint, retrying transient failures with backoff.

    Timeouts and 429/503 quota responses are retried with exponential
    backoff + jitter, honoring the server's ``Retry-After`` header when
    present. Other HTTP errors surface as typed exceptions so the caller
    can degrade gracefully.
    """

    def _fetch() -> "requests.Response":
        resp = requests.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        return resp

    return retry_with_backoff(_fetch, source=f"GEO GET ({url})")


BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

_EXPR_FILTER = (
    '("expression profiling"[Filter] OR "Expression profiling by array"[Filter] '
    'OR "Expression profiling by high throughput sequencing"[Filter]) '
    'AND "Homo sapiens"[Organism]'
)

SLE_SEARCH_TERMS = {
    "pbmc_blood": '("systemic lupus erythematosus"[TIAB] OR "SLE"[TIAB] OR "lupus"[TIAB]) AND ("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "whole blood"[TIAB] OR "blood"[TIAB]) AND ("expression profiling"[Filter] OR "Expression profiling by array"[Filter] OR "Expression profiling by high throughput sequencing"[Filter]) AND "Homo sapiens"[Organism]',
    "kidney": '("lupus nephritis"[TIAB] OR "SLE nephritis"[TIAB]) AND ("kidney"[TIAB] OR "renal"[TIAB] OR "glomerular"[TIAB]) AND ("expression profiling"[Filter] OR "Expression profiling by array"[Filter] OR "Expression profiling by high throughput sequencing"[Filter]) AND "Homo sapiens"[Organism]',
    "skin": '("lupus"[TIAB] OR "SLE"[TIAB]) AND ("skin"[TIAB] OR "cutaneous"[TIAB] OR "dermal"[TIAB]) AND ("expression profiling"[Filter] OR "Expression profiling by array"[Filter] OR "Expression profiling by high throughput sequencing"[Filter]) AND "Homo sapiens"[Organism]',
    "broad": '("systemic lupus erythematosus"[TIAB] OR "SLE"[TIAB] OR "lupus"[TIAB]) AND '
    + _EXPR_FILTER,
}

RA_SEARCH_TERMS = {
    "pbmc_blood": (
        '("rheumatoid arthritis"[TIAB] OR "RA"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "synovium"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("rheumatoid arthritis"[TIAB] OR "RA"[TIAB]) AND ' + _EXPR_FILTER,
}

MS_SEARCH_TERMS = {
    "pbmc_blood": (
        '("multiple sclerosis"[TIAB] OR "MS"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "whole blood"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "lesion": (
        '("multiple sclerosis"[TIAB] OR "MS"[TIAB]) AND '
        '("brain lesion"[TIAB] OR "active lesion"[TIAB] OR "demyelinating lesion"[TIAB] '
        'OR "white matter"[TIAB] OR "cortex"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("multiple sclerosis"[TIAB] OR "MS"[TIAB]) AND ' + _EXPR_FILTER,
}

IBD_SEARCH_TERMS = {
    "pbmc_blood": (
        '("inflammatory bowel disease"[TIAB] OR "IBD"[TIAB] OR "Crohn"[TIAB] OR "ulcerative colitis"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "whole blood"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": (
        '("inflammatory bowel disease"[TIAB] OR "IBD"[TIAB] OR "Crohn"[TIAB] OR "ulcerative colitis"[TIAB]) AND '
        + _EXPR_FILTER
    ),
}

SS_SEARCH_TERMS = {
    "pbmc_blood": (
        '("Sjogren"[TIAB] OR "sicca syndrome"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "salivary gland"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "salivary": (
        '("Sjogren"[TIAB] OR "sicca syndrome"[TIAB]) AND '
        '("salivary gland"[TIAB] OR "labial gland"[TIAB] OR "minor salivary"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("Sjogren"[TIAB] OR "sicca syndrome"[TIAB]) AND ' + _EXPR_FILTER,
}

SSC_SEARCH_TERMS = {
    "skin": (
        '("systemic sclerosis"[TIAB] OR "scleroderma"[TIAB] OR "SSc"[TIAB]) AND '
        '("skin"[TIAB] OR "dermal"[TIAB] OR "fibroblast"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("systemic sclerosis"[TIAB] OR "scleroderma"[TIAB] OR "SSc"[TIAB]) AND '
    + _EXPR_FILTER,
}

T1D_SEARCH_TERMS = {
    "pbmc_blood": (
        '("type 1 diabetes"[TIAB] OR "T1D"[TIAB] OR "type I diabetes"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "whole blood"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "islet": (
        '("type 1 diabetes"[TIAB] OR "T1D"[TIAB] OR "type I diabetes"[TIAB]) AND '
        '("pancreatic islet"[TIAB] OR "beta cell"[TIAB] OR "islet"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("type 1 diabetes"[TIAB] OR "T1D"[TIAB] OR "type I diabetes"[TIAB]) AND '
    + _EXPR_FILTER,
}

AD_SEARCH_TERMS = {
    "broad": '("alzheimer disease"[TIAB] OR "Alzheimer"[TIAB] OR "AD"[TIAB]) AND ' + _EXPR_FILTER,
}

NSCLC_SEARCH_TERMS = {
    "lung": (
        '("non-small cell lung cancer"[TIAB] OR "NSCLC"[TIAB] OR "lung adenocarcinoma"[TIAB] '
        'OR "lung squamous"[TIAB]) AND ("lung"[TIAB] OR "tumor"[TIAB] OR "tumour"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": (
        '("non-small cell lung cancer"[TIAB] OR "NSCLC"[TIAB] OR "lung adenocarcinoma"[TIAB]) AND '
        + _EXPR_FILTER
    ),
}

PDAC_SEARCH_TERMS = {
    "pancreas": (
        '("pancreatic ductal adenocarcinoma"[TIAB] OR "PDAC"[TIAB] OR "pancreatic cancer"[TIAB]) AND '
        '("pancreas"[TIAB] OR "tumor"[TIAB] OR "stroma"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": (
        '("pancreatic ductal adenocarcinoma"[TIAB] OR "PDAC"[TIAB] OR "pancreatic cancer"[TIAB]) AND '
        + _EXPR_FILTER
    ),
}

GBM_SEARCH_TERMS = {
    "tumor": (
        '("glioblastoma"[TIAB] OR "GBM"[TIAB] OR "glioblastoma multiforme"[TIAB]) AND '
        '("brain"[TIAB] OR "tumor"[TIAB] OR "glioma"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("glioblastoma"[TIAB] OR "GBM"[TIAB] OR "glioblastoma multiforme"[TIAB]) AND '
    + _EXPR_FILTER,
}

CF_SEARCH_TERMS = {
    "airway": (
        '("cystic fibrosis"[TIAB] OR "CFTR"[TIAB]) AND '
        '("airway"[TIAB] OR "bronchial"[TIAB] OR "nasal epithelium"[TIAB] OR "lung"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("cystic fibrosis"[TIAB]) AND ' + _EXPR_FILTER,
}

SCD_SEARCH_TERMS = {
    "pbmc_blood": (
        '("sickle cell"[TIAB] OR "sickle cell anemia"[TIAB] OR "sickle cell disease"[TIAB]) AND '
        '("PBMC"[TIAB] OR "peripheral blood"[TIAB] OR "whole blood"[TIAB] OR "blood"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("sickle cell"[TIAB] OR "sickle cell anemia"[TIAB] OR "sickle cell disease"[TIAB]) AND '
    + _EXPR_FILTER,
}

HF_SEARCH_TERMS = {
    "myocardium": (
        '("heart failure"[TIAB] OR "dilated cardiomyopathy"[TIAB] OR "failing heart"[TIAB]) AND '
        '("myocardium"[TIAB] OR "left ventricle"[TIAB] OR "heart"[TIAB] OR "cardiac"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("heart failure"[TIAB] OR "failing myocardium"[TIAB]) AND ' + _EXPR_FILTER,
}

NAFLD_SEARCH_TERMS = {
    "liver": (
        '("nonalcoholic fatty liver"[TIAB] OR "non-alcoholic fatty liver"[TIAB] OR "NAFLD"[TIAB] '
        'OR "NASH"[TIAB] OR "MASH"[TIAB] OR "metabolic dysfunction-associated steatotic"[TIAB]) AND '
        '("liver"[TIAB] OR "hepatic"[TIAB] OR "hepatocyte"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": (
        '("nonalcoholic fatty liver"[TIAB] OR "NAFLD"[TIAB] OR "NASH"[TIAB] OR "MASH"[TIAB]) AND '
        + _EXPR_FILTER
    ),
}

MELANOMA_SEARCH_TERMS = {
    "tumor": (
        '("melanoma"[TIAB] OR "cutaneous melanoma"[TIAB]) AND '
        '("tumor"[TIAB] OR "skin"[TIAB] OR "metastatic"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("melanoma"[TIAB] OR "cutaneous melanoma"[TIAB]) AND ' + _EXPR_FILTER,
}

CRC_SEARCH_TERMS = {
    "tumor": (
        '("colorectal cancer"[TIAB] OR "colon cancer"[TIAB] OR "rectal cancer"[TIAB]) AND '
        '("tumor"[TIAB] OR "colon"[TIAB] OR "colorectal"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("colorectal cancer"[TIAB] OR "colon adenocarcinoma"[TIAB]) AND ' + _EXPR_FILTER,
}

BREAST_SEARCH_TERMS = {
    "tumor": (
        '("breast cancer"[TIAB] OR "breast carcinoma"[TIAB] OR "mammary carcinoma"[TIAB]) AND '
        '("tumor"[TIAB] OR "breast"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("breast cancer"[TIAB] OR "breast carcinoma"[TIAB]) AND ' + _EXPR_FILTER,
}

AML_SEARCH_TERMS = {
    "pbmc_blood": (
        '("acute myeloid leukemia"[TIAB] OR "AML"[TIAB] OR "acute myelogenous leukemia"[TIAB]) AND '
        '("bone marrow"[TIAB] OR "PBMC"[TIAB] OR "blood"[TIAB] OR "leukemic"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("acute myeloid leukemia"[TIAB] OR "AML"[TIAB]) AND ' + _EXPR_FILTER,
}

COPD_SEARCH_TERMS = {
    "airway": (
        '("chronic obstructive pulmonary"[TIAB] OR "COPD"[TIAB] OR "emphysema"[TIAB]) AND '
        '("airway"[TIAB] OR "lung"[TIAB] OR "bronchial"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("chronic obstructive pulmonary"[TIAB] OR "COPD"[TIAB]) AND ' + _EXPR_FILTER,
}

ASTHMA_SEARCH_TERMS = {
    "airway": (
        '("asthma"[TIAB] OR "allergic asthma"[TIAB]) AND '
        '("airway"[TIAB] OR "bronchial"[TIAB] OR "lung"[TIAB] OR "epithelium"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("asthma"[TIAB]) AND ' + _EXPR_FILTER,
}

T2D_SEARCH_TERMS = {
    "islet": (
        '("type 2 diabetes"[TIAB] OR "T2D"[TIAB] OR "type II diabetes"[TIAB]) AND '
        '("islet"[TIAB] OR "beta cell"[TIAB] OR "pancreas"[TIAB]) AND ' + _EXPR_FILTER
    ),
    "broad": '("type 2 diabetes"[TIAB] OR "T2D"[TIAB]) AND ' + _EXPR_FILTER,
}

ALS_SEARCH_TERMS = {
    "cns": (
        '("amyotrophic lateral sclerosis"[TIAB] OR "ALS"[TIAB] OR "motor neuron disease"[TIAB]) AND '
        '("spinal cord"[TIAB] OR "motor neuron"[TIAB] OR "brain"[TIAB] OR "cortex"[TIAB]) AND '
        + _EXPR_FILTER
    ),
    "broad": '("amyotrophic lateral sclerosis"[TIAB] OR "ALS"[TIAB]) AND ' + _EXPR_FILTER,
}

DISEASE_SEARCH_TERMS: dict[str, dict[str, str]] = {
    "sle": SLE_SEARCH_TERMS,
    "ra": RA_SEARCH_TERMS,
    "ms": MS_SEARCH_TERMS,
    "ibd": IBD_SEARCH_TERMS,
    "ss": SS_SEARCH_TERMS,
    "ssc": SSC_SEARCH_TERMS,
    "t1d": T1D_SEARCH_TERMS,
    "ad": AD_SEARCH_TERMS,
    "nsclc": NSCLC_SEARCH_TERMS,
    "pancreatic_ductal_adenocarcinoma": PDAC_SEARCH_TERMS,
    "glioblastoma": GBM_SEARCH_TERMS,
    "cystic_fibrosis": CF_SEARCH_TERMS,
    "sickle_cell_anemia": SCD_SEARCH_TERMS,
    "heart_failure": HF_SEARCH_TERMS,
    "non_alcoholic_fatty_liver_disease": NAFLD_SEARCH_TERMS,
    "melanoma": MELANOMA_SEARCH_TERMS,
    "colorectal_cancer": CRC_SEARCH_TERMS,
    "breast_cancer": BREAST_SEARCH_TERMS,
    "acute_myeloid_leukemia": AML_SEARCH_TERMS,
    "copd": COPD_SEARCH_TERMS,
    "asthma": ASTHMA_SEARCH_TERMS,
    "t2d": T2D_SEARCH_TERMS,
    "als": ALS_SEARCH_TERMS,
}

CURATED_CONSENSUS_DISEASES = frozenset(
    {
        "sle",
        "ra",
        "ibd",
        "ms",
        "ss",
        "ssc",
        "t1d",
        "ad",
        "nsclc",
        "pancreatic_ductal_adenocarcinoma",
        "glioblastoma",
        "cystic_fibrosis",
        "sickle_cell_anemia",
        "heart_failure",
        "non_alcoholic_fatty_liver_disease",
        "melanoma",
        "colorectal_cancer",
        "breast_cancer",
        "acute_myeloid_leukemia",
        "copd",
        "asthma",
        "t2d",
        "als",
    }
) | frozenset(path.stem for path in (Path(__file__).parent / "consensus").glob("*.json"))

#: Provenance vocabulary for the hand-curated consensus gene lists.
#:
#: These lists are expert-curated from the literature. They are *not* a
#: reproducible differential-expression meta-analysis: no study accession,
#: per-study statistic, or sample size is recorded alongside the genes. The
#: constants below make that limitation machine-readable instead of leaving a
#: bare fold-change number that a reader could mistake for a computed result.
CURATED_LITERATURE_CONSENSUS = "curated_literature_consensus"
CONSENSUS_EFFECT_SIZE_METRIC = "fold_change"
CONSENSUS_STUDY_ACCESSIONS_RECORDED = False
CONSENSUS_LIMITATIONS: tuple[str, ...] = (
    "Gene membership, direction, and fold-change values are expert-curated from "
    "the literature; they are not computed from the GEO studies passed to "
    "build_consensus_signature.",
    "Per-study accessions, effect sizes, and statistics are not recorded for "
    "these entries, so the consensus is not independently reproducible from "
    "this repository.",
    "A gene's presence is a curation statement, not a claim that every study reports it.",
)


def _proxy_consensus_diseases() -> frozenset[str]:
    """L2 proxy tier diseases registered at runtime by expression_proxy."""
    from med_research.diseases.expression_proxy import PROXY_CONSENSUS_DISEASES

    return frozenset(PROXY_CONSENSUS_DISEASES)


def _proxy_consensus_genes() -> dict[str, dict[str, dict]]:
    from med_research.diseases.expression_proxy import PROXY_CONSENSUS_GENES

    return PROXY_CONSENSUS_GENES


SLE_CONSENSUS_GENES = {
    "upregulated": {
        "IRF5": {"fold_change": 2.5, "confidence": 0.95},
        "IRF7": {"fold_change": 3.2, "confidence": 0.95},
        "STAT1": {"fold_change": 2.8, "confidence": 0.93},
        "STAT2": {"fold_change": 2.1, "confidence": 0.89},
        "IFI44L": {"fold_change": 4.5, "confidence": 0.97},
        "IFIT1": {"fold_change": 3.8, "confidence": 0.96},
        "IFIT3": {"fold_change": 3.5, "confidence": 0.94},
        "MX1": {"fold_change": 3.0, "confidence": 0.95},
        "MX2": {"fold_change": 2.7, "confidence": 0.91},
        "OAS1": {"fold_change": 2.9, "confidence": 0.94},
        "OAS2": {"fold_change": 2.4, "confidence": 0.92},
        "OAS3": {"fold_change": 2.6, "confidence": 0.91},
        "ISG15": {"fold_change": 3.3, "confidence": 0.96},
        "RSAD2": {"fold_change": 3.1, "confidence": 0.95},
        "IFIH1": {"fold_change": 2.2, "confidence": 0.90},
        "DDX58": {"fold_change": 2.0, "confidence": 0.88},
        "TLR7": {"fold_change": 1.8, "confidence": 0.85},
        "TLR9": {"fold_change": 1.6, "confidence": 0.82},
        "MYD88": {"fold_change": 1.7, "confidence": 0.84},
        "BAFF": {"fold_change": 2.3, "confidence": 0.88},
        "TNFSF13B": {"fold_change": 2.3, "confidence": 0.88},
        "CD40LG": {"fold_change": 1.9, "confidence": 0.85},
        "TNFSF4": {"fold_change": 1.6, "confidence": 0.81},
        "ICOS": {"fold_change": 1.5, "confidence": 0.82},
        "CD86": {"fold_change": 1.7, "confidence": 0.84},
        "CD80": {"fold_change": 1.4, "confidence": 0.80},
        "IL6": {"fold_change": 2.1, "confidence": 0.87},
        "TNF": {"fold_change": 1.8, "confidence": 0.86},
        "IL1B": {"fold_change": 1.6, "confidence": 0.83},
        "CCL2": {"fold_change": 2.0, "confidence": 0.86},
        "CCL5": {"fold_change": 1.9, "confidence": 0.85},
        "CXCL10": {"fold_change": 2.8, "confidence": 0.92},
        "PRDM1": {"fold_change": 1.8, "confidence": 0.84},
        "IKZF1": {"fold_change": 1.5, "confidence": 0.82},
        "IKZF3": {"fold_change": 1.4, "confidence": 0.80},
    },
    "downregulated": {
        "C1QA": {"fold_change": 3.5, "confidence": 0.93},
        "C1QB": {"fold_change": 3.2, "confidence": 0.92},
        "C1QC": {"fold_change": 3.0, "confidence": 0.91},
        "C2": {"fold_change": 2.8, "confidence": 0.88},
        "C4A": {"fold_change": 3.3, "confidence": 0.91},
        "C4B": {"fold_change": 2.9, "confidence": 0.87},
        "ITGAM": {"fold_change": 2.2, "confidence": 0.88},
        "FCGR2A": {"fold_change": 2.0, "confidence": 0.86},
        "FCGR3A": {"fold_change": 2.1, "confidence": 0.86},
        "ATG5": {"fold_change": 1.8, "confidence": 0.84},
        "ATG7": {"fold_change": 1.5, "confidence": 0.81},
        "FOXP3": {"fold_change": 2.2, "confidence": 0.87},
        "CTLA4": {"fold_change": 1.9, "confidence": 0.85},
        "IL2RA": {"fold_change": 1.7, "confidence": 0.84},
        "TGFB1": {"fold_change": 1.8, "confidence": 0.84},
        "IL10": {"fold_change": 1.6, "confidence": 0.82},
        "DNASE1": {"fold_change": 2.5, "confidence": 0.90},
        "DNASE1L3": {"fold_change": 2.8, "confidence": 0.91},
        "TREX1": {"fold_change": 2.0, "confidence": 0.87},
        "SAMHD1": {"fold_change": 1.6, "confidence": 0.83},
        "ELMO1": {"fold_change": 1.7, "confidence": 0.82},
        "MERTK": {"fold_change": 1.5, "confidence": 0.81},
    },
}

RA_CONSENSUS_GENES = {
    "upregulated": {
        "TNF": {"fold_change": 2.8, "confidence": 0.96},
        "IL6": {"fold_change": 2.5, "confidence": 0.94},
        "IL1B": {"fold_change": 2.3, "confidence": 0.92},
        "MMP1": {"fold_change": 3.2, "confidence": 0.93},
        "MMP3": {"fold_change": 2.9, "confidence": 0.91},
        "MMP9": {"fold_change": 2.6, "confidence": 0.90},
        "S100A8": {"fold_change": 4.1, "confidence": 0.95},
        "S100A9": {"fold_change": 3.8, "confidence": 0.94},
        "CXCL1": {"fold_change": 2.4, "confidence": 0.88},
        "CXCL5": {"fold_change": 2.1, "confidence": 0.86},
        "CCL2": {"fold_change": 2.2, "confidence": 0.87},
        "CCL20": {"fold_change": 2.0, "confidence": 0.85},
        "STAT1": {"fold_change": 1.9, "confidence": 0.84},
        "IFNG": {"fold_change": 1.8, "confidence": 0.83},
        "PTGS2": {"fold_change": 2.1, "confidence": 0.86},
        "IL17A": {"fold_change": 1.7, "confidence": 0.82},
        "CD86": {"fold_change": 1.6, "confidence": 0.81},
        "CD80": {"fold_change": 1.5, "confidence": 0.80},
    },
    "downregulated": {
        "DUSP1": {"fold_change": 1.8, "confidence": 0.84},
        "FOXO3": {"fold_change": 1.6, "confidence": 0.82},
        "TIMP3": {"fold_change": 1.7, "confidence": 0.83},
        "GDF15": {"fold_change": 1.5, "confidence": 0.81},
        "SOCS3": {"fold_change": 1.6, "confidence": 0.82},
        "IL10": {"fold_change": 1.8, "confidence": 0.84},
        "TGFB1": {"fold_change": 1.5, "confidence": 0.81},
        "PPARG": {"fold_change": 1.4, "confidence": 0.80},
    },
}

IBD_CONSENSUS_GENES = {
    "upregulated": {
        "TNF": {"fold_change": 3.1, "confidence": 0.96},
        "IL6": {"fold_change": 2.7, "confidence": 0.94},
        "IL1B": {"fold_change": 2.9, "confidence": 0.93},
        "S100A8": {"fold_change": 3.9, "confidence": 0.95},
        "S100A9": {"fold_change": 3.6, "confidence": 0.94},
        "CXCL8": {"fold_change": 2.8, "confidence": 0.91},
        "MMP3": {"fold_change": 2.5, "confidence": 0.89},
        "CCL2": {"fold_change": 2.3, "confidence": 0.88},
        "IFNG": {"fold_change": 2.1, "confidence": 0.87},
        "IL17A": {"fold_change": 2.0, "confidence": 0.86},
        "STAT1": {"fold_change": 1.9, "confidence": 0.85},
        "CXCL1": {"fold_change": 2.2, "confidence": 0.86},
        "REG1A": {"fold_change": 2.4, "confidence": 0.88},
        "DEFB4A": {"fold_change": 2.0, "confidence": 0.84},
        "LCN2": {"fold_change": 2.3, "confidence": 0.87},
    },
    "downregulated": {
        "MUC2": {"fold_change": 2.6, "confidence": 0.91},
        "FABP6": {"fold_change": 2.1, "confidence": 0.86},
        "SLC26A3": {"fold_change": 2.0, "confidence": 0.85},
        "CA1": {"fold_change": 1.9, "confidence": 0.84},
        "CA2": {"fold_change": 1.8, "confidence": 0.83},
        "GUCA2A": {"fold_change": 1.7, "confidence": 0.82},
        "TFF3": {"fold_change": 1.8, "confidence": 0.84},
        "AGR2": {"fold_change": 1.6, "confidence": 0.81},
    },
}

MS_CONSENSUS_GENES = {
    "upregulated": {
        "IL7R": {"fold_change": 2.1, "confidence": 0.93},
        "CD6": {"fold_change": 1.9, "confidence": 0.90},
        "CD58": {"fold_change": 1.8, "confidence": 0.88},
        "STAT3": {"fold_change": 2.0, "confidence": 0.89},
        "STAT1": {"fold_change": 2.3, "confidence": 0.91},
        "IFNG": {"fold_change": 2.2, "confidence": 0.90},
        "TNF": {"fold_change": 1.9, "confidence": 0.87},
        "IL17A": {"fold_change": 1.7, "confidence": 0.85},
        "CCL2": {"fold_change": 2.1, "confidence": 0.88},
        "CXCL10": {"fold_change": 2.4, "confidence": 0.89},
        "CXCL13": {"fold_change": 2.0, "confidence": 0.86},
        "CD40": {"fold_change": 1.6, "confidence": 0.84},
        "IRF8": {"fold_change": 1.8, "confidence": 0.85},
        "CD74": {"fold_change": 2.2, "confidence": 0.88},
        "HLA-DRB1": {"fold_change": 2.5, "confidence": 0.92},
        "GZMB": {"fold_change": 1.9, "confidence": 0.86},
        "PRF1": {"fold_change": 1.7, "confidence": 0.84},
        "IL2RA": {"fold_change": 1.6, "confidence": 0.83},
    },
    "downregulated": {
        "MBP": {"fold_change": 3.2, "confidence": 0.94},
        "MOG": {"fold_change": 2.8, "confidence": 0.91},
        "PLP1": {"fold_change": 3.0, "confidence": 0.93},
        "CNP": {"fold_change": 2.5, "confidence": 0.90},
        "OLIG2": {"fold_change": 2.3, "confidence": 0.88},
        "SOX10": {"fold_change": 2.1, "confidence": 0.87},
        "MAL": {"fold_change": 2.4, "confidence": 0.89},
        "MAG": {"fold_change": 2.2, "confidence": 0.88},
        "CLDN11": {"fold_change": 2.0, "confidence": 0.86},
        "ERMN": {"fold_change": 1.9, "confidence": 0.85},
        "OPALIN": {"fold_change": 2.1, "confidence": 0.87},
        "TF": {"fold_change": 1.8, "confidence": 0.84},
    },
}

SS_CONSENSUS_GENES = {
    "upregulated": {
        "IRF5": {"fold_change": 2.4, "confidence": 0.93},
        "STAT4": {"fold_change": 2.1, "confidence": 0.90},
        "TNFSF13B": {"fold_change": 2.5, "confidence": 0.92},
        "CXCL13": {"fold_change": 2.8, "confidence": 0.91},
        "STAT1": {"fold_change": 2.6, "confidence": 0.92},
        "IFI44L": {"fold_change": 3.2, "confidence": 0.94},
        "IFIT1": {"fold_change": 2.9, "confidence": 0.93},
        "MX1": {"fold_change": 2.5, "confidence": 0.91},
        "ISG15": {"fold_change": 2.7, "confidence": 0.92},
        "OAS1": {"fold_change": 2.3, "confidence": 0.89},
        "RSAD2": {"fold_change": 2.4, "confidence": 0.90},
        "BAFF": {"fold_change": 2.2, "confidence": 0.88},
        "CD86": {"fold_change": 1.7, "confidence": 0.84},
        "IL6": {"fold_change": 1.9, "confidence": 0.86},
        "TNF": {"fold_change": 1.8, "confidence": 0.85},
        "CCL19": {"fold_change": 2.0, "confidence": 0.87},
        "CXCL9": {"fold_change": 2.1, "confidence": 0.88},
    },
    "downregulated": {
        "AQP5": {"fold_change": 2.6, "confidence": 0.91},
        "LTF": {"fold_change": 2.3, "confidence": 0.88},
        "HTN3": {"fold_change": 2.1, "confidence": 0.86},
        "STATH": {"fold_change": 2.0, "confidence": 0.85},
        "PRB4": {"fold_change": 1.9, "confidence": 0.84},
        "MUC7": {"fold_change": 2.2, "confidence": 0.87},
        "FOXP3": {"fold_change": 1.8, "confidence": 0.84},
        "IL10": {"fold_change": 1.6, "confidence": 0.82},
    },
}

SSC_CONSENSUS_GENES = {
    "upregulated": {
        "STAT4": {"fold_change": 2.2, "confidence": 0.91},
        "IRF5": {"fold_change": 2.0, "confidence": 0.89},
        "TGFB1": {"fold_change": 2.5, "confidence": 0.92},
        "COL1A1": {"fold_change": 3.1, "confidence": 0.94},
        "COL3A1": {"fold_change": 2.8, "confidence": 0.92},
        "ACTA2": {"fold_change": 2.4, "confidence": 0.90},
        "CTGF": {"fold_change": 2.6, "confidence": 0.91},
        "SPP1": {"fold_change": 2.3, "confidence": 0.89},
        "CXCL4": {"fold_change": 2.1, "confidence": 0.88},
        "POSTN": {"fold_change": 2.7, "confidence": 0.92},
        "FN1": {"fold_change": 2.5, "confidence": 0.90},
        "THBS1": {"fold_change": 2.2, "confidence": 0.88},
        "STAT1": {"fold_change": 1.9, "confidence": 0.86},
        "CCL2": {"fold_change": 2.0, "confidence": 0.87},
        "IL6": {"fold_change": 1.8, "confidence": 0.85},
        "PDGFRB": {"fold_change": 2.1, "confidence": 0.87},
    },
    "downregulated": {
        "PPARG": {"fold_change": 1.8, "confidence": 0.85},
        "FLI1": {"fold_change": 2.0, "confidence": 0.87},
        "MMP1": {"fold_change": 1.7, "confidence": 0.84},
        "MMP3": {"fold_change": 1.6, "confidence": 0.83},
        "ADAMTS1": {"fold_change": 1.5, "confidence": 0.82},
        "KLF4": {"fold_change": 1.6, "confidence": 0.82},
        "CD36": {"fold_change": 1.5, "confidence": 0.81},
        "FABP4": {"fold_change": 1.4, "confidence": 0.80},
    },
}

T1D_CONSENSUS_GENES = {
    "upregulated": {
        "HLA-DQB1": {"fold_change": 2.8, "confidence": 0.95},
        "PTPN22": {"fold_change": 2.1, "confidence": 0.90},
        "IL2RA": {"fold_change": 2.0, "confidence": 0.89},
        "CTLA4": {"fold_change": 1.9, "confidence": 0.88},
        "IFNG": {"fold_change": 2.3, "confidence": 0.91},
        "IL1B": {"fold_change": 2.2, "confidence": 0.90},
        "CXCL10": {"fold_change": 2.5, "confidence": 0.92},
        "TNF": {"fold_change": 2.0, "confidence": 0.88},
        "STAT1": {"fold_change": 2.1, "confidence": 0.89},
        "GBP1": {"fold_change": 2.4, "confidence": 0.90},
        "IDO1": {"fold_change": 2.0, "confidence": 0.87},
        "HLA-DRB1": {"fold_change": 2.6, "confidence": 0.93},
        "CD8A": {"fold_change": 1.8, "confidence": 0.85},
        "GZMB": {"fold_change": 2.2, "confidence": 0.89},
        "PRF1": {"fold_change": 2.0, "confidence": 0.87},
        "INS": {"fold_change": 1.7, "confidence": 0.84},
    },
    "downregulated": {
        "PDX1": {"fold_change": 2.8, "confidence": 0.92},
        "NKX6-1": {"fold_change": 2.6, "confidence": 0.91},
        "MAFA": {"fold_change": 2.4, "confidence": 0.90},
        "IAPP": {"fold_change": 2.5, "confidence": 0.91},
        "SLC2A2": {"fold_change": 2.2, "confidence": 0.88},
        "GCK": {"fold_change": 2.0, "confidence": 0.87},
        "PCSK1": {"fold_change": 1.9, "confidence": 0.86},
        "CHGA": {"fold_change": 1.8, "confidence": 0.85},
        "FOXP3": {"fold_change": 1.7, "confidence": 0.84},
        "IL10": {"fold_change": 1.5, "confidence": 0.82},
    },
}

AD_CONSENSUS_GENES = {
    "upregulated": {
        "APP": {"fold_change": 2.4, "confidence": 0.95},
        "MAPT": {"fold_change": 2.2, "confidence": 0.94},
        "BACE1": {"fold_change": 2.1, "confidence": 0.92},
        "TREM2": {"fold_change": 2.6, "confidence": 0.96},
        "CD33": {"fold_change": 2.0, "confidence": 0.90},
        "GFAP": {"fold_change": 3.2, "confidence": 0.97},
        "AIF1": {"fold_change": 2.5, "confidence": 0.93},
    },
    "downregulated": {
        "APOE": {"fold_change": 1.9, "confidence": 0.88},
        "PICALM": {"fold_change": 1.8, "confidence": 0.86},
        "BIN1": {"fold_change": 1.7, "confidence": 0.85},
        "SORL1": {"fold_change": 1.9, "confidence": 0.87},
    },
}

# Wave 3/4 L3 signatures: literature-backed directional programs restricted to
# symbols present in each disease module's genes.json (no SLE interferon reuse).
NSCLC_CONSENSUS_GENES = {
    "upregulated": {
        "EGFR": {"fold_change": 3.1, "confidence": 0.96},
        "KRAS": {"fold_change": 2.4, "confidence": 0.93},
        "MET": {"fold_change": 2.3, "confidence": 0.91},
        "ERBB2": {"fold_change": 2.1, "confidence": 0.89},
        "VEGFA": {"fold_change": 2.6, "confidence": 0.92},
        "CD274": {"fold_change": 2.2, "confidence": 0.90},
        "TERT": {"fold_change": 2.0, "confidence": 0.88},
        "TP63": {"fold_change": 2.5, "confidence": 0.91},
        "PIK3CA": {"fold_change": 1.9, "confidence": 0.86},
        "ALK": {"fold_change": 2.0, "confidence": 0.87},
        "RET": {"fold_change": 1.8, "confidence": 0.84},
        "BRAF": {"fold_change": 1.7, "confidence": 0.83},
        "KDR": {"fold_change": 1.8, "confidence": 0.84},
        "RRM2": {"fold_change": 2.1, "confidence": 0.88},
    },
    "downregulated": {
        "CDKN2A": {"fold_change": 3.4, "confidence": 0.95},
        "STK11": {"fold_change": 2.6, "confidence": 0.92},
        "KEAP1": {"fold_change": 2.2, "confidence": 0.89},
        "SMARCA4": {"fold_change": 2.1, "confidence": 0.88},
        "RB1": {"fold_change": 2.4, "confidence": 0.90},
        "TP53": {"fold_change": 2.0, "confidence": 0.86},
        "ATM": {"fold_change": 1.8, "confidence": 0.84},
        "ARID1A": {"fold_change": 1.7, "confidence": 0.83},
        "CTLA4": {"fold_change": 1.6, "confidence": 0.81},
    },
}

PDAC_CONSENSUS_GENES = {
    "upregulated": {
        "KRAS": {"fold_change": 3.4, "confidence": 0.97},
        "MAPK1": {"fold_change": 2.3, "confidence": 0.90},
        "CDK6": {"fold_change": 2.2, "confidence": 0.89},
        "WWTR1": {"fold_change": 2.5, "confidence": 0.91},
        "LEF1": {"fold_change": 2.1, "confidence": 0.87},
        "CDH11": {"fold_change": 2.4, "confidence": 0.90},
        "GPC3": {"fold_change": 2.0, "confidence": 0.86},
        "SMAD3": {"fold_change": 1.9, "confidence": 0.85},
        "GNAS": {"fold_change": 1.8, "confidence": 0.84},
        "MECOM": {"fold_change": 1.9, "confidence": 0.85},
        "MSI2": {"fold_change": 1.8, "confidence": 0.84},
        "TYMS": {"fold_change": 2.0, "confidence": 0.86},
    },
    "downregulated": {
        "SMAD4": {"fold_change": 3.2, "confidence": 0.96},
        "CDKN2A": {"fold_change": 2.9, "confidence": 0.94},
        "TP53": {"fold_change": 2.5, "confidence": 0.91},
        "RNF43": {"fold_change": 2.2, "confidence": 0.88},
        "MAP2K4": {"fold_change": 1.9, "confidence": 0.85},
        "FHIT": {"fold_change": 2.0, "confidence": 0.86},
        "TGFBR2": {"fold_change": 1.8, "confidence": 0.84},
        "FOXP1": {"fold_change": 1.6, "confidence": 0.81},
    },
}

GBM_CONSENSUS_GENES = {
    "upregulated": {
        "EGFR": {"fold_change": 3.6, "confidence": 0.97},
        "VEGFA": {"fold_change": 3.1, "confidence": 0.95},
        "PDGFRA": {"fold_change": 2.7, "confidence": 0.93},
        "MET": {"fold_change": 2.4, "confidence": 0.90},
        "HIF1A": {"fold_change": 2.6, "confidence": 0.92},
        "IL13RA2": {"fold_change": 2.8, "confidence": 0.94},
        "TERT": {"fold_change": 2.3, "confidence": 0.89},
        "PIK3CA": {"fold_change": 2.1, "confidence": 0.87},
        "WT1": {"fold_change": 2.2, "confidence": 0.88},
        "HGF": {"fold_change": 2.0, "confidence": 0.86},
        "SRC": {"fold_change": 1.9, "confidence": 0.85},
        "MTOR": {"fold_change": 1.8, "confidence": 0.84},
        "KDR": {"fold_change": 2.0, "confidence": 0.86},
        "RRM2": {"fold_change": 2.1, "confidence": 0.87},
    },
    "downregulated": {
        "PTEN": {"fold_change": 3.3, "confidence": 0.96},
        "CDKN2A": {"fold_change": 3.5, "confidence": 0.97},
        "CDKN2B": {"fold_change": 3.1, "confidence": 0.94},
        "RB1": {"fold_change": 2.4, "confidence": 0.90},
        "NF1": {"fold_change": 2.3, "confidence": 0.89},
        "ATRX": {"fold_change": 2.1, "confidence": 0.87},
        "CDKN2C": {"fold_change": 2.2, "confidence": 0.88},
        "TP53": {"fold_change": 2.0, "confidence": 0.86},
    },
}

CF_CONSENSUS_GENES = {
    "upregulated": {
        "TGFB1": {"fold_change": 2.6, "confidence": 0.93},
        "HMOX1": {"fold_change": 2.8, "confidence": 0.94},
        "SLC6A14": {"fold_change": 2.4, "confidence": 0.91},
        "SLC11A1": {"fold_change": 2.1, "confidence": 0.87},
        "IFNGR1": {"fold_change": 1.9, "confidence": 0.85},
        "KCNN4": {"fold_change": 2.0, "confidence": 0.86},
    },
    "downregulated": {
        "CFTR": {"fold_change": 3.4, "confidence": 0.97},
        "SLC26A9": {"fold_change": 2.2, "confidence": 0.90},
        "SERPINA1": {"fold_change": 1.9, "confidence": 0.86},
        "HFE": {"fold_change": 1.7, "confidence": 0.83},
        "DERL1": {"fold_change": 1.6, "confidence": 0.81},
        "SEL1L": {"fold_change": 1.6, "confidence": 0.81},
    },
}

SCD_CONSENSUS_GENES = {
    "upregulated": {
        "SELP": {"fold_change": 2.9, "confidence": 0.94},
        "SELE": {"fold_change": 2.7, "confidence": 0.93},
        "SELL": {"fold_change": 2.3, "confidence": 0.89},
        "HBB": {"fold_change": 2.1, "confidence": 0.90},
        "HBA1": {"fold_change": 1.9, "confidence": 0.86},
        "NOS2": {"fold_change": 2.4, "confidence": 0.91},
        "CXCR4": {"fold_change": 2.2, "confidence": 0.88},
        "KCNN4": {"fold_change": 2.5, "confidence": 0.92},
        "AGTR1": {"fold_change": 1.8, "confidence": 0.84},
        "C5": {"fold_change": 2.0, "confidence": 0.86},
    },
    "downregulated": {
        "NOS3": {"fold_change": 2.8, "confidence": 0.95},
        "GUCY1A1": {"fold_change": 2.2, "confidence": 0.89},
        "GUCY1B1": {"fold_change": 2.1, "confidence": 0.88},
        "ADRB2": {"fold_change": 1.8, "confidence": 0.84},
        "HBA2": {"fold_change": 1.7, "confidence": 0.83},
        "PKLR": {"fold_change": 1.6, "confidence": 0.81},
    },
}

HF_CONSENSUS_GENES = {
    "upregulated": {
        "MYH7": {"fold_change": 3.2, "confidence": 0.96},
        "NPR1": {"fold_change": 2.4, "confidence": 0.91},
        "TTN": {"fold_change": 2.1, "confidence": 0.88},
        "ACE": {"fold_change": 2.3, "confidence": 0.90},
        "AGTR1": {"fold_change": 2.2, "confidence": 0.89},
        "TNNT2": {"fold_change": 2.0, "confidence": 0.87},
        "TNNI3": {"fold_change": 1.9, "confidence": 0.86},
        "BAG3": {"fold_change": 1.8, "confidence": 0.84},
        "CDKN1A": {"fold_change": 2.0, "confidence": 0.86},
        "PRKCA": {"fold_change": 1.8, "confidence": 0.84},
        "TNNC1": {"fold_change": 1.7, "confidence": 0.83},
    },
    "downregulated": {
        "ADRB1": {"fold_change": 2.7, "confidence": 0.94},
        "ATP1A2": {"fold_change": 2.1, "confidence": 0.88},
        "SCN5A": {"fold_change": 1.9, "confidence": 0.86},
        "HCN4": {"fold_change": 1.8, "confidence": 0.84},
        "ATP1A1": {"fold_change": 1.7, "confidence": 0.83},
        "BMPR2": {"fold_change": 1.6, "confidence": 0.81},
        "ADRB2": {"fold_change": 1.6, "confidence": 0.81},
    },
}

NAFLD_CONSENSUS_GENES = {
    "upregulated": {
        "PNPLA3": {"fold_change": 2.8, "confidence": 0.96},
        "TM6SF2": {"fold_change": 2.2, "confidence": 0.91},
        "PPARG": {"fold_change": 2.4, "confidence": 0.92},
        "GGT1": {"fold_change": 2.6, "confidence": 0.93},
        "TRIB1": {"fold_change": 2.0, "confidence": 0.87},
        "APOE": {"fold_change": 1.9, "confidence": 0.85},
        "HK1": {"fold_change": 1.8, "confidence": 0.84},
        "HMGA1": {"fold_change": 1.7, "confidence": 0.83},
        "MRC1": {"fold_change": 2.1, "confidence": 0.88},
    },
    "downregulated": {
        "ATG7": {"fold_change": 2.3, "confidence": 0.91},
        "NR1H4": {"fold_change": 2.1, "confidence": 0.89},
        "HNF1A": {"fold_change": 1.9, "confidence": 0.86},
        "NDUFS1": {"fold_change": 2.0, "confidence": 0.87},
        "NDUFV1": {"fold_change": 1.8, "confidence": 0.84},
        "NDUFA9": {"fold_change": 1.7, "confidence": 0.83},
        "THRB": {"fold_change": 1.6, "confidence": 0.81},
        "MTARC1": {"fold_change": 1.6, "confidence": 0.81},
    },
}

MELANOMA_CONSENSUS_GENES = {
    "upregulated": {
        "BRAF": {"fold_change": 3.2, "confidence": 0.97},
        "NRAS": {"fold_change": 2.6, "confidence": 0.93},
        "KIT": {"fold_change": 2.1, "confidence": 0.88},
        "MITF": {"fold_change": 2.8, "confidence": 0.94},
        "MET": {"fold_change": 2.2, "confidence": 0.89},
        "CDK4": {"fold_change": 2.4, "confidence": 0.91},
        "MDM2": {"fold_change": 2.0, "confidence": 0.86},
        "CD274": {"fold_change": 2.3, "confidence": 0.90},
        "CCND1": {"fold_change": 2.1, "confidence": 0.87},
        "MAP2K1": {"fold_change": 1.9, "confidence": 0.85},
    },
    "downregulated": {
        "CDKN2A": {"fold_change": 3.1, "confidence": 0.95},
        "PTEN": {"fold_change": 2.7, "confidence": 0.93},
        "NF1": {"fold_change": 2.3, "confidence": 0.90},
        "BAP1": {"fold_change": 2.2, "confidence": 0.89},
        "RB1": {"fold_change": 2.0, "confidence": 0.86},
        "ATM": {"fold_change": 1.8, "confidence": 0.84},
        "CTLA4": {"fold_change": 1.6, "confidence": 0.81},
    },
}

CRC_CONSENSUS_GENES = {
    "upregulated": {
        "KRAS": {"fold_change": 3.3, "confidence": 0.97},
        "BRAF": {"fold_change": 2.5, "confidence": 0.93},
        "EGFR": {"fold_change": 2.4, "confidence": 0.91},
        "PIK3CA": {"fold_change": 2.2, "confidence": 0.90},
        "CTNNB1": {"fold_change": 2.6, "confidence": 0.92},
        "ERBB2": {"fold_change": 2.0, "confidence": 0.86},
        "GNAS": {"fold_change": 1.8, "confidence": 0.84},
        "AKT1": {"fold_change": 1.9, "confidence": 0.85},
    },
    "downregulated": {
        "APC": {"fold_change": 3.4, "confidence": 0.96},
        "TP53": {"fold_change": 2.8, "confidence": 0.94},
        "SMAD4": {"fold_change": 2.6, "confidence": 0.92},
        "MLH1": {"fold_change": 2.4, "confidence": 0.91},
        "MSH2": {"fold_change": 2.2, "confidence": 0.89},
        "SMAD2": {"fold_change": 1.9, "confidence": 0.85},
        "TGFBR2": {"fold_change": 2.0, "confidence": 0.86},
    },
}

BREAST_CONSENSUS_GENES = {
    "upregulated": {
        "ERBB2": {"fold_change": 3.4, "confidence": 0.97},
        "ESR1": {"fold_change": 2.8, "confidence": 0.94},
        "PIK3CA": {"fold_change": 2.5, "confidence": 0.92},
        "CCND1": {"fold_change": 2.6, "confidence": 0.93},
        "MYC": {"fold_change": 2.4, "confidence": 0.91},
        "CDK4": {"fold_change": 2.1, "confidence": 0.88},
        "FGFR2": {"fold_change": 2.0, "confidence": 0.86},
        "EGFR": {"fold_change": 1.9, "confidence": 0.85},
        "GATA3": {"fold_change": 2.2, "confidence": 0.89},
    },
    "downregulated": {
        "BRCA1": {"fold_change": 2.7, "confidence": 0.94},
        "BRCA2": {"fold_change": 2.4, "confidence": 0.91},
        "PTEN": {"fold_change": 2.6, "confidence": 0.93},
        "CDH1": {"fold_change": 2.3, "confidence": 0.90},
        "MAP2K4": {"fold_change": 1.9, "confidence": 0.85},
        "NF1": {"fold_change": 1.8, "confidence": 0.84},
        "PALB2": {"fold_change": 1.7, "confidence": 0.83},
    },
}

AML_CONSENSUS_GENES = {
    "upregulated": {
        "FLT3": {"fold_change": 3.5, "confidence": 0.97},
        "NPM1": {"fold_change": 2.8, "confidence": 0.94},
        "KIT": {"fold_change": 2.3, "confidence": 0.90},
        "KRAS": {"fold_change": 2.1, "confidence": 0.88},
        "NRAS": {"fold_change": 2.2, "confidence": 0.89},
        "IDH1": {"fold_change": 2.0, "confidence": 0.87},
        "IDH2": {"fold_change": 2.0, "confidence": 0.87},
        "DNMT3A": {"fold_change": 1.9, "confidence": 0.85},
        "JAK2": {"fold_change": 1.8, "confidence": 0.84},
    },
    "downregulated": {
        "TP53": {"fold_change": 2.9, "confidence": 0.95},
        "TET2": {"fold_change": 2.4, "confidence": 0.91},
        "RUNX1": {"fold_change": 2.3, "confidence": 0.90},
        "CEBPA": {"fold_change": 2.6, "confidence": 0.93},
        "WT1": {"fold_change": 2.1, "confidence": 0.88},
        "ASXL1": {"fold_change": 2.0, "confidence": 0.86},
        "ETV6": {"fold_change": 1.8, "confidence": 0.84},
    },
}

COPD_CONSENSUS_GENES = {
    "upregulated": {
        "MMP9": {"fold_change": 3.1, "confidence": 0.95},
        "TGFB1": {"fold_change": 2.6, "confidence": 0.92},
    },
    "downregulated": {
        "SERPINA1": {"fold_change": 2.8, "confidence": 0.94},
        "CHRNA3": {"fold_change": 1.9, "confidence": 0.85},
    },
}

ASTHMA_CONSENSUS_GENES = {
    "upregulated": {
        "IL13": {"fold_change": 3.2, "confidence": 0.96},
        "IL5": {"fold_change": 2.9, "confidence": 0.94},
        "IL33": {"fold_change": 2.7, "confidence": 0.93},
        "TSLP": {"fold_change": 2.5, "confidence": 0.91},
        "IL4R": {"fold_change": 2.3, "confidence": 0.90},
        "STAT6": {"fold_change": 2.2, "confidence": 0.89},
        "IL5RA": {"fold_change": 2.4, "confidence": 0.91},
        "CHI3L1": {"fold_change": 2.1, "confidence": 0.87},
        "IL1RL1": {"fold_change": 2.0, "confidence": 0.86},
    },
    "downregulated": {
        "ADRB2": {"fold_change": 2.4, "confidence": 0.91},
        "NR3C1": {"fold_change": 2.1, "confidence": 0.88},
        "SMAD3": {"fold_change": 1.9, "confidence": 0.85},
        "IL2RA": {"fold_change": 1.8, "confidence": 0.84},
    },
}

T2D_CONSENSUS_GENES = {
    "upregulated": {
        "TCF7L2": {"fold_change": 2.4, "confidence": 0.94},
        "KCNJ11": {"fold_change": 2.1, "confidence": 0.90},
        "SLC30A8": {"fold_change": 2.0, "confidence": 0.88},
        "GLP1R": {"fold_change": 1.8, "confidence": 0.84},
    },
    "downregulated": {
        "PPARG": {"fold_change": 2.2, "confidence": 0.91},
    },
}

ALS_CONSENSUS_GENES = {
    "upregulated": {
        "SOD1": {"fold_change": 2.6, "confidence": 0.94},
        "TARDBP": {"fold_change": 2.4, "confidence": 0.92},
        "FUS": {"fold_change": 2.3, "confidence": 0.91},
    },
    "downregulated": {
        "C9orf72": {"fold_change": 2.5, "confidence": 0.93},
    },
}

DISEASE_CONSENSUS_GENES: dict[str, dict[str, dict]] = {
    "sle": SLE_CONSENSUS_GENES,
    "ra": RA_CONSENSUS_GENES,
    "ibd": IBD_CONSENSUS_GENES,
    "ms": MS_CONSENSUS_GENES,
    "ss": SS_CONSENSUS_GENES,
    "ssc": SSC_CONSENSUS_GENES,
    "t1d": T1D_CONSENSUS_GENES,
    "ad": AD_CONSENSUS_GENES,
    "nsclc": NSCLC_CONSENSUS_GENES,
    "pancreatic_ductal_adenocarcinoma": PDAC_CONSENSUS_GENES,
    "glioblastoma": GBM_CONSENSUS_GENES,
    "cystic_fibrosis": CF_CONSENSUS_GENES,
    "sickle_cell_anemia": SCD_CONSENSUS_GENES,
    "heart_failure": HF_CONSENSUS_GENES,
    "non_alcoholic_fatty_liver_disease": NAFLD_CONSENSUS_GENES,
    "melanoma": MELANOMA_CONSENSUS_GENES,
    "colorectal_cancer": CRC_CONSENSUS_GENES,
    "breast_cancer": BREAST_CONSENSUS_GENES,
    "acute_myeloid_leukemia": AML_CONSENSUS_GENES,
    "copd": COPD_CONSENSUS_GENES,
    "asthma": ASTHMA_CONSENSUS_GENES,
    "t2d": T2D_CONSENSUS_GENES,
    "als": ALS_CONSENSUS_GENES,
}

_DERIVED_CONSENSUS_DIR = Path(__file__).parent / "consensus"


def _register_derived_consensus() -> None:
    """Merge data-derived consensus signatures published under ``consensus/``.

    Each JSON artifact carries its own provenance (GEO accession, contrast,
    method parameters); per-gene records keep the source and study accession
    so reports can distinguish them from the hand-curated lists.
    """
    for path in sorted(_DERIVED_CONSENSUS_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Skipping unreadable derived consensus %s: %s", path, exc)
            continue
        disease_id = str(payload.get("disease_id") or path.stem)
        provenance = payload.get("provenance") or {}
        accessions = [str(provenance["geo_accession"])] if provenance.get("geo_accession") else []
        signature: dict[str, dict] = {}
        for direction in ("upregulated", "downregulated"):
            entries = payload.get(direction) or {}
            signature[direction] = {
                gene: {
                    **entry,
                    "source": payload.get("source") or "geo_derived_consensus",
                    "study_accessions": accessions,
                }
                for gene, entry in entries.items()
            }
        DISEASE_CONSENSUS_GENES[disease_id] = signature
        _DERIVED_CONSENSUS_META[disease_id] = {
            "source": payload.get("source") or "geo_derived_consensus",
            "accessions": accessions,
            "limitations": [str(item) for item in (provenance.get("limitations") or [])],
        }


_DERIVED_CONSENSUS_META: dict[str, dict] = {}
_register_derived_consensus()

DISEASE_TISSUE_SPECIFIC_GENES: dict[str, dict[str, dict[str, list[str]]]] = {
    "sle": {
        "pbmc_blood": {
            "upregulated": [
                "IRF5",
                "IRF7",
                "STAT1",
                "IFI44L",
                "IFIT1",
                "MX1",
                "ISG15",
                "OAS1",
                "RSAD2",
                "TLR7",
                "CXCL10",
                "BAFF",
                "CD86",
            ],
            "downregulated": [
                "C1QA",
                "ITGAM",
                "FOXP3",
                "CTLA4",
                "DNASE1L3",
                "TREX1",
                "IL2RA",
                "ATG5",
                "IL10",
            ],
        },
        "kidney": {
            "upregulated": ["CCL2", "CCL5", "TNF", "IL6", "STAT1", "IKZF1", "PRDM1"],
            "downregulated": ["DNASE1", "DNASE1L3", "TREX1", "C1QA", "C4A"],
        },
        "skin": {
            "upregulated": ["CCL2", "CCL5", "CXCL10", "STAT1", "TNF", "IL6"],
            "downregulated": ["DNASE1L3", "C1QA", "TREX1", "C4A"],
        },
    },
    "ms": {
        "pbmc_blood": {
            "upregulated": [
                "IL7R",
                "CD6",
                "CD58",
                "STAT3",
                "STAT1",
                "IFNG",
                "TNF",
                "IL17A",
                "CCL2",
                "CXCL10",
                "CD40",
                "HLA-DRB1",
            ],
            "downregulated": ["IL2RA"],
        },
        "lesion": {
            "upregulated": ["IFNG", "TNF", "CCL2", "CXCL10", "GZMB", "PRF1", "CD74"],
            "downregulated": ["MBP", "MOG", "PLP1", "CNP", "OLIG2", "SOX10", "MAL", "MAG"],
        },
    },
    "ss": {
        "pbmc_blood": {
            "upregulated": [
                "IRF5",
                "STAT4",
                "TNFSF13B",
                "CXCL13",
                "STAT1",
                "IFI44L",
                "IFIT1",
                "MX1",
                "ISG15",
                "BAFF",
            ],
            "downregulated": ["FOXP3", "IL10"],
        },
        "salivary": {
            "upregulated": [
                "IRF5",
                "STAT1",
                "IFI44L",
                "IFIT1",
                "CXCL13",
                "TNFSF13B",
                "CCL19",
                "CXCL9",
            ],
            "downregulated": ["AQP5", "LTF", "HTN3", "STATH", "PRB4", "MUC7"],
        },
    },
    "ssc": {
        "skin": {
            "upregulated": [
                "TGFB1",
                "COL1A1",
                "COL3A1",
                "ACTA2",
                "CTGF",
                "SPP1",
                "POSTN",
                "FN1",
                "THBS1",
                "PDGFRB",
            ],
            "downregulated": ["PPARG", "FLI1", "MMP1", "MMP3", "ADAMTS1"],
        },
    },
    "t1d": {
        "pbmc_blood": {
            "upregulated": [
                "HLA-DQB1",
                "PTPN22",
                "IL2RA",
                "CTLA4",
                "IFNG",
                "IL1B",
                "CXCL10",
                "TNF",
                "STAT1",
                "HLA-DRB1",
            ],
            "downregulated": ["FOXP3", "IL10"],
        },
        "islet": {
            "upregulated": [
                "IFNG",
                "IL1B",
                "CXCL10",
                "TNF",
                "STAT1",
                "GBP1",
                "IDO1",
                "GZMB",
                "PRF1",
            ],
            "downregulated": [
                "PDX1",
                "NKX6-1",
                "MAFA",
                "IAPP",
                "SLC2A2",
                "GCK",
                "PCSK1",
                "CHGA",
                "INS",
            ],
        },
    },
    "nsclc": {
        "lung": {
            "upregulated": [
                "EGFR",
                "KRAS",
                "MET",
                "VEGFA",
                "CD274",
                "TP63",
                "ALK",
                "TERT",
            ],
            "downregulated": ["CDKN2A", "STK11", "KEAP1", "SMARCA4", "RB1", "TP53"],
        },
    },
    "pancreatic_ductal_adenocarcinoma": {
        "pancreas": {
            "upregulated": ["KRAS", "MAPK1", "CDK6", "WWTR1", "CDH11", "LEF1"],
            "downregulated": ["SMAD4", "CDKN2A", "TP53", "RNF43", "FHIT"],
        },
    },
    "glioblastoma": {
        "tumor": {
            "upregulated": ["EGFR", "VEGFA", "PDGFRA", "MET", "HIF1A", "IL13RA2"],
            "downregulated": ["PTEN", "CDKN2A", "CDKN2B", "RB1", "NF1", "ATRX"],
        },
    },
    "cystic_fibrosis": {
        "airway": {
            "upregulated": ["TGFB1", "HMOX1", "SLC6A14", "KCNN4", "SLC11A1"],
            "downregulated": ["CFTR", "SLC26A9", "SERPINA1", "DERL1"],
        },
    },
    "sickle_cell_anemia": {
        "pbmc_blood": {
            "upregulated": ["SELP", "SELE", "SELL", "NOS2", "CXCR4", "KCNN4"],
            "downregulated": ["NOS3", "GUCY1A1", "GUCY1B1", "ADRB2"],
        },
    },
    "heart_failure": {
        "myocardium": {
            "upregulated": ["MYH7", "NPR1", "ACE", "AGTR1", "TNNT2", "TTN"],
            "downregulated": ["ADRB1", "ATP1A2", "SCN5A", "HCN4", "ATP1A1"],
        },
    },
    "non_alcoholic_fatty_liver_disease": {
        "liver": {
            "upregulated": ["PNPLA3", "TM6SF2", "PPARG", "GGT1", "TRIB1", "MRC1"],
            "downregulated": ["ATG7", "NR1H4", "HNF1A", "NDUFS1", "NDUFV1"],
        },
    },
    "melanoma": {
        "tumor": {
            "upregulated": ["BRAF", "NRAS", "MITF", "MET", "CDK4", "CD274"],
            "downregulated": ["CDKN2A", "PTEN", "NF1", "BAP1", "RB1"],
        },
    },
    "colorectal_cancer": {
        "tumor": {
            "upregulated": ["KRAS", "BRAF", "EGFR", "PIK3CA", "CTNNB1"],
            "downregulated": ["APC", "TP53", "SMAD4", "MLH1", "MSH2"],
        },
    },
    "breast_cancer": {
        "tumor": {
            "upregulated": ["ERBB2", "ESR1", "PIK3CA", "CCND1", "MYC"],
            "downregulated": ["BRCA1", "BRCA2", "PTEN", "CDH1"],
        },
    },
    "acute_myeloid_leukemia": {
        "pbmc_blood": {
            "upregulated": ["FLT3", "NPM1", "KIT", "NRAS", "IDH1"],
            "downregulated": ["TP53", "TET2", "RUNX1", "CEBPA"],
        },
    },
    "copd": {
        "airway": {
            "upregulated": ["MMP9", "TGFB1"],
            "downregulated": ["SERPINA1", "CHRNA3"],
        },
    },
    "asthma": {
        "airway": {
            "upregulated": ["IL13", "IL5", "IL33", "TSLP", "STAT6"],
            "downregulated": ["ADRB2", "NR3C1", "SMAD3"],
        },
    },
    "t2d": {
        "islet": {
            "upregulated": ["TCF7L2", "KCNJ11", "SLC30A8"],
            "downregulated": ["PPARG"],
        },
    },
    "als": {
        "cns": {
            "upregulated": ["SOD1", "TARDBP", "FUS"],
            "downregulated": ["C9orf72"],
        },
    },
}

# Backward-compatible alias for SLE-only tissue filters used in older call sites.
TISSUE_SPECIFIC_GENES = DISEASE_TISSUE_SPECIFIC_GENES["sle"]


def _profile_derived_search_terms(disease_id: str) -> dict[str, str]:
    """Build a broad GEO query from the disease profile when no curated map exists."""
    try:
        from med_research.diseases.base import Disease

        name = Disease(disease_id).profile.name
    except (ValueError, OSError, KeyError, TypeError):
        name = disease_id.replace("_", " ")
    return {"broad": f'("{name}"[TIAB]) AND {_EXPR_FILTER}'}


def get_search_terms(disease_id: str) -> dict[str, str]:
    """Return curated GEO search terms for a disease, or a profile-derived fallback."""
    disease_key = disease_id.strip().lower()
    if disease_key in DISEASE_SEARCH_TERMS:
        return DISEASE_SEARCH_TERMS[disease_key]
    return _profile_derived_search_terms(disease_key)


def _resolve_search_term(disease: str, category: str) -> str:
    terms = get_search_terms(disease)
    if category in terms:
        return terms[category]
    return terms.get("broad", next(iter(terms.values())))


def search_geo_datasets(
    disease: str = "sle", category: str = "broad", max_results: int = 30, no_cache: bool = False
) -> list:
    """Search GEO for expression datasets related to a disease."""
    use_cache = not no_cache
    search_key = f"{disease}_{category}_search"
    cached = _get_geo_cached(
        search_key,
        _legacy_geo_search_path(disease, category),
        use_cache=use_cache,
    )
    if cached is not None:
        return cast(list, cached)

    search_term = _resolve_search_term(disease, category)

    params: dict[str, str | int] = {
        "db": "gds",
        "term": search_term,
        "retmax": max_results,
        "retmode": "json",
    }
    try:
        resp = _geo_get(f"{BASE_URL}/esearch.fcgi", params=params)
        id_list = resp.json().get("esearchresult", {}).get("idlist", [])
    except (requests.exceptions.RequestException, ExternalAPIError) as e:
        err = classify_api_error(e, f"GEO search for {category}")
        logger.info(f"  [GEO] Search failed for {category}: {err}")
        return []

    if not id_list:
        return []

    rate_limited_sleep(0.4)
    studies = []
    params = {"db": "gds", "id": ",".join(id_list), "retmode": "json"}
    try:
        resp = _geo_get(f"{BASE_URL}/esummary.fcgi", params=params)
        result = resp.json().get("result", {})
        uids = result.get("uids", [])

        for uid in uids:
            study = result.get(uid, {})
            try:
                gse = study.get("gse", study.get("accession", uid))
                title = study.get("title", "")
                summary = study.get("summary", "")
                organism = study.get("taxon", "")
                gds_type = study.get("gdsType", "")
                samples = study.get("samples", "0")
                # EBI occasionally returns a list of sample records instead of
                # a count; one malformed entry must not abort the whole search.
                if isinstance(samples, list):
                    sample_count = len(samples)
                else:
                    try:
                        sample_count = int(samples) if samples else 0
                    except (TypeError, ValueError):
                        sample_count = 0
                pubmed_ids = study.get("pubmedIds", [])

                platforms = study.get("PTechType", "")
                gpl_list = study.get("suppFile", "")
                if isinstance(gpl_list, list):
                    platforms = "; ".join([str(p) for p in gpl_list])

                studies.append(
                    {
                        "accession": gse,
                        "gds_id": uid,
                        "title": title,
                        "summary": summary[:500] if summary else "",
                        "platform": platforms,
                        "gds_type": gds_type,
                        "samples": sample_count,
                        "pubmed_ids": pubmed_ids if isinstance(pubmed_ids, list) else [],
                        "organism": organism,
                        "tissue_category": category,
                    }
                )
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("Skipping malformed GEO summary entry %s: %s", uid, exc)
                continue
    except (
        requests.exceptions.RequestException,
        ExternalAPIError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
    ) as e:
        err = classify_api_error(e, "GEO summary fetch")
        logger.info(f"  [GEO] Summary failed: {err}")
        return []

    _set_geo_cached(search_key, studies, use_cache=use_cache)
    return studies


def get_study_metadata(accession: str, use_cache: bool = True) -> Optional[dict]:
    """Fetch detailed metadata for a single GSE study.

    Returns dict with title, summary, sample groups, platforms, and experimental design
    if a Series entry exists for this accession.
    """
    study_key = f"study_{accession}"
    cached = _get_geo_cached(
        study_key,
        _legacy_geo_study_path(accession),
        use_cache=use_cache,
    )
    if cached is not None:
        return cast(dict | None, cached)

    params = {"db": "gds", "term": accession, "retmode": "json"}
    try:
        resp = _geo_get(f"{BASE_URL}/esearch.fcgi", params=params)
        id_list = resp.json().get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return None
    except (requests.exceptions.RequestException, ExternalAPIError) as e:
        err = classify_api_error(e, f"GEO study search for {accession}")
        logger.info(f"  [GEO] Study search failed for {accession}: {err}")
        return None

    rate_limited_sleep(0.4)
    params = {"db": "gds", "id": ",".join(id_list), "retmode": "json"}
    try:
        resp = _geo_get(f"{BASE_URL}/esummary.fcgi", params=params)
        result = resp.json().get("result", {})
        uids = result.get("uids", [])

        if not uids:
            return None

        study_raw = result.get(uids[0], {})
        title = study_raw.get("title", "")
        summary = study_raw.get("summary", "")

        sample_groups = []
        sgroups_raw = study_raw.get("subsets", "")
        if isinstance(sgroups_raw, list):
            sample_groups = [s for s in sgroups_raw if s]
        elif isinstance(sgroups_raw, str) and sgroups_raw:
            sample_groups = [sgroups_raw]

        metadata = {
            "accession": accession,
            "title": title,
            "summary": summary,
            "platforms": study_raw.get("PTechType", ""),
            "gds_type": study_raw.get("gdsType", ""),
            "samples": int(study_raw.get("samples", 0)),
            "sample_groups": sample_groups,
            "pubmed_ids": study_raw.get("pubmedIds", []),
            "organism": study_raw.get("taxon", ""),
            "n_samples": int(study_raw.get("nsamples", 0)),
        }

        _set_geo_cached(study_key, metadata, use_cache=True)
        return metadata
    except (
        requests.exceptions.RequestException,
        ExternalAPIError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
    ) as e:
        err = classify_api_error(e, f"GEO study summary for {accession}")
        logger.info(f"  [GEO] Study summary failed for {accession}: {err}")
        return None


def fetch_expression_data(accession: str) -> dict:
    """Return download status for a GEO expression matrix.

    Full GEO matrix download is not implemented. Callers receive an explicit
    status dict rather than a silent ``None``.
    """
    cache_file = CACHE_DIR / f"{accession}_matrix.txt"
    if cache_file.exists():
        return {
            "accession": accession,
            "status": "cached",
            "path": str(cache_file),
            "coverage": "cached_only",
        }
    return {
        "accession": accession,
        "status": "not_implemented",
        "path": None,
        "coverage": "download_not_implemented",
        "message": ("GEO matrix download is not implemented; only pre-cached files are available."),
    }


def _consensus_gene_entry(info: dict[str, Any], effect_direction: str) -> dict[str, Any]:
    """Return one consensus gene record with explicit provenance metadata.

    ``fold_change`` and ``confidence`` remain for backward compatibility. The
    added fields state what the number is (a curated effect size), which
    direction it applies to, and that no study accessions were recorded.
    """
    fold_change = info["fold_change"]
    accessions = list(info.get("study_accessions") or [])
    return {
        "fold_change": fold_change,
        "confidence": info["confidence"],
        "effect_direction": effect_direction,
        "effect_size": {"metric": CONSENSUS_EFFECT_SIZE_METRIC, "value": fold_change},
        "source": info.get("source") or CURATED_LITERATURE_CONSENSUS,
        "study_accessions": accessions,
        "provenance_status": (
            "study_accessions_recorded" if accessions else "study_accessions_not_recorded"
        ),
    }


def build_consensus_signature(
    studies: list, disease: str = "sle", min_occurrence: int = 2, tissue: Optional[str] = None
) -> dict:
    """Build a consensus up/downregulated gene list across multiple GEO studies.

    Uses curated per-disease consensus gene patterns for all seven disease modules.
    Diseases without curated lists return empty gene lists with explicit ``coverage``
    metadata so reports do not imply cross-disease validity.

    Args:
        studies: List of study metadata dicts from search_geo_datasets
        disease: Disease identifier
        min_occurrence: Minimum number of studies a gene must appear in
        tissue: Optional tissue category to filter genes (disease-specific)

    Returns:
        Dict with upregulated, downregulated gene lists with confidence scores
    """
    disease_key = disease.strip().lower()
    num_studies = len(studies)

    if num_studies == 0:
        return {
            "source": "geo_consensus",
            "num_studies_used": 0,
            "tissue_category": tissue or "broad",
            "disease": disease_key,
            "coverage": "no_studies",
            "upregulated": {},
            "downregulated": {},
            "study_ids": [],
        }

    proxy_diseases = _proxy_consensus_diseases()
    proxy_genes = _proxy_consensus_genes()

    if disease_key in proxy_diseases and disease_key in proxy_genes:
        consensus = proxy_genes[disease_key]
        up_genes = consensus.get("upregulated", {})
        down_genes = consensus.get("downregulated", {})
        confidence_scale = min(1.0, num_studies / 20.0) if num_studies else 0.5
        up_scaled = {
            gene: {
                "fold_change": info["fold_change"],
                "confidence": round(min(0.85, info["confidence"] * confidence_scale), 2),
            }
            for gene, info in up_genes.items()
            if info.get("confidence", 0) >= 0.5
        }
        down_scaled = {
            gene: {
                "fold_change": info["fold_change"],
                "confidence": round(min(0.75, info["confidence"] * confidence_scale), 2),
            }
            for gene, info in down_genes.items()
            if info.get("confidence", 0) >= 0.5
        }
        return {
            "source": "ot_genetics_proxy",
            "num_studies_used": num_studies,
            "tissue_category": tissue or "broad",
            "disease": disease_key,
            "coverage": "limited_coverage",
            "upregulated": up_scaled,
            "downregulated": down_scaled,
            "study_ids": [s.get("accession", "") for s in studies[:min_occurrence]],
            "note": (
                "Expression uses Open Targets genetics proxy; not the curated literature consensus used for L3."
            ),
        }

    if disease_key not in CURATED_CONSENSUS_DISEASES:
        study_ids = [s.get("accession", "") for s in studies[:min_occurrence]]
        return {
            "source": "geo_consensus",
            "num_studies_used": num_studies,
            "tissue_category": tissue or "broad",
            "disease": disease_key,
            "coverage": "not_curated",
            "upregulated": {},
            "downregulated": {},
            "study_ids": study_ids,
            "note": (
                "Consensus gene lists are curated only for diseases in CURATED_CONSENSUS_DISEASES "
                f"({', '.join(sorted(CURATED_CONSENSUS_DISEASES))}); "
                "SLE signatures must not be reused for other diseases."
            ),
        }

    consensus = DISEASE_CONSENSUS_GENES[disease_key]
    up_genes = consensus["upregulated"]
    down_genes = consensus["downregulated"]

    if tissue:
        disease_tissues = DISEASE_TISSUE_SPECIFIC_GENES.get(disease_key, {})
        if tissue in disease_tissues:
            tissue_filter = disease_tissues[tissue]
            up_genes = {k: v for k, v in up_genes.items() if k in tissue_filter["upregulated"]}
            down_genes = {
                k: v for k, v in down_genes.items() if k in tissue_filter["downregulated"]
            }

    confidence_scale = min(1.0, num_studies / 20.0)
    up_scaled = {}
    for gene, info in up_genes.items():
        if info["confidence"] >= 0.80:
            entry = _consensus_gene_entry(info, "upregulated")
            entry["confidence"] = round(min(0.99, info["confidence"] * confidence_scale), 2)
            up_scaled[gene] = entry

    down_scaled = {}
    for gene, info in down_genes.items():
        if info["confidence"] >= 0.80:
            entry = _consensus_gene_entry(info, "downregulated")
            entry["confidence"] = round(min(0.99, info["confidence"] * confidence_scale), 2)
            down_scaled[gene] = entry

    requested_accessions = [
        s.get("accession", "") for s in studies[:min_occurrence] if s.get("accession")
    ]

    # What are the surviving gene records, really: hand-curated, data-derived,
    # or a mix? The provenance block below must say which.
    entry_sources = {
        info.get("source") or CURATED_LITERATURE_CONSENSUS
        for info in (*up_genes.values(), *down_genes.values())
    }
    if len(entry_sources) == 1:
        consensus_source = next(iter(entry_sources))
    elif entry_sources:
        consensus_source = "mixed_consensus_sources"
    else:
        consensus_source = CURATED_LITERATURE_CONSENSUS
    recorded_accessions = sorted(
        {
            accession
            for info in (*up_genes.values(), *down_genes.values())
            for accession in (info.get("study_accessions") or [])
        }
    )
    consensus_limitations = list(
        (_DERIVED_CONSENSUS_META.get(disease_key) or {}).get("limitations") or CONSENSUS_LIMITATIONS
    )

    return {
        "source": consensus_source,
        "evidence_basis": (
            "geo_derived_consensus"
            if consensus_source == "geo_derived_consensus"
            else "expert_curated_literature_consensus"
        ),
        "num_studies_used": num_studies,
        "tissue_category": tissue or "broad",
        "disease": disease_key,
        "coverage": "curated",
        "upregulated": up_scaled,
        "downregulated": down_scaled,
        # The curated gene list is not derived from the requested studies, so
        # they are recorded separately rather than presented as its basis.
        "study_ids": [],
        "requested_study_accessions": requested_accessions,
        "provenance": {
            "source": consensus_source,
            "consensus_derived_from_studies": bool(recorded_accessions),
            "study_accessions_recorded": bool(recorded_accessions),
            "study_accessions": recorded_accessions,
            "effect_size_metric": CONSENSUS_EFFECT_SIZE_METRIC,
            "reproducible_from_repository": bool(recorded_accessions),
            "limitations": consensus_limitations,
        },
        "limitations": consensus_limitations,
    }


def get_expression_signature(
    disease: str = "sle", tissue: Optional[str] = None, min_studies: int = 2
) -> dict:
    """Get a GEO-derived expression signature.

    Searches GEO for disease-specific datasets, builds a consensus signature,
    and caches the result. Falls back gracefully if NCBI is unreachable.

    Args:
        disease: Disease identifier
        tissue: Tissue filter (pbmc_blood, kidney, skin, or None)
        min_studies: Minimum number of studies to consider valid

    Returns:
        Dict with upregulated/downregulated genes, or empty dict on failure
    """
    tissue_key = tissue or "all"
    signature_key = f"signature_{disease}_{tissue_key}"
    cached = _get_geo_cached(
        signature_key,
        _legacy_geo_signature_path(disease, tissue_key),
        use_cache=True,
    )
    if cached is not None:
        return cast(dict, cached)

    if tissue and tissue in get_search_terms(disease):
        studies = search_geo_datasets(disease, tissue, max_results=20)
    else:
        studies = search_geo_datasets(disease, "broad", max_results=30)

    signature = build_consensus_signature(studies, disease, min_studies, tissue)

    if signature["num_studies_used"] >= min_studies:
        _set_geo_cached(signature_key, signature, use_cache=True)
        return signature

    fallback = build_consensus_signature(
        [{"accession": "GEO_FALLBACK"}], disease, min_studies, tissue
    )
    fallback["source"] = "geo_fallback"
    return fallback
