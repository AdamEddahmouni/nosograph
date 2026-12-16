---
description: How NosoGraph structures disease modules, claims, evidence, provenance, and runtime databases across versioned sources and local builds.
---

# Data Model

## Disease module schema

Each disease lives at `src/med_research/diseases/{disease_id}/`:

```text
{disease_id}/
├── config.py              # Pipeline parameters (Python)
└── data/
    ├── profile.json       # Disease metadata
    ├── genes.json         # Gene catalog
    ├── drugs.json         # Drug catalog
    ├── pathways.json      # Pathway associations
    └── relationships.json # Knowledge graph edges
```

Optional: `adverse_events.json`, `scores.py`, expression overlays in config.

## Validation contract

`Disease.validate()` returns per-field status (`ok`, `empty`, `missing`, or `invalid: <message>`). Strict mode (`disease validate --strict`) gates L2 readiness.

Required config fields for L2 (`tier_model.CONFIG_FIELDS`):

- `SYMPTOMS`, `PUBMED_QUERIES`, `TRIAL_QUERY`, `GWAS_SEARCH_TERMS`
- `CAR_T_SCORES`, `DRUG_SAFETY_RISK` (when drugs exist)

`SCREENING_PROFILE` is populated by `scripts/populate_disease_configs.py` but is not part of the strict L2 gate.

## Readiness tiers

| Tier | Criteria |
|------|----------|
| L0 | Missing core KG JSON files |
| L1 | Partial KG or config gaps |
| L2 | Strict validation pass |
| L3 | L2 + entry in `CURATED_CONSENSUS_DISEASES` (hand-curated literature consensus; study accessions not recorded) |

Implementation: `diseases/tier_model.py`, `pipeline/gene_expression/geo.py`.

## Universal Biomedical Store

SQLite database (default `data/biomedical.sqlite3`):

| Entity | Description |
|--------|-------------|
| `entities` | Ontology terms (MONDO, HP, GO, …) |
| `claims` | Typed assertions (e.g., HAS_PHENOTYPE) |
| `claim_evidence` | Supporting evidence records linked to claims |
| `resource_snapshots` | Import provenance |

Import adapters: `biomed/imports/`.

## Evidence Workspace store

SQLite (default `data/evidence_workspace.sqlite3`):

- Saved workspace dossiers, alerts, notification settings, deliveries, and reviews (Compare V2 history lives in the biomedical store's research runs)
- Session-scoped researcher auth

## Runtime vs versioned data

| Data | Location | Versioned |
|------|----------|-----------|
| Disease KG JSON | `src/med_research/diseases/` | Yes |
| Biomed DB | `data/biomedical.sqlite3` | No (local build) |
| Workspace DB | `data/evidence_workspace.sqlite3` | No |
| Batch reports | `data/reports/` | Partial |

## Corpus statistics (current public snapshot)

- **{{NG_REGISTRY_MODULES}}** discoverable modules — broad registry coverage, not equivalent to curation depth (see [coverage](../data/coverage.md))
- **{{NG_CI_VALIDATED}}** CI-validated curated diseases (original set)
- **{{NG_L2_STRICT_VALIDATED}}** strict L2-validated modules (n=500 sample)
- **2** L3 curated literature consensus modules (n=500 sample; consensus membership is 23)
