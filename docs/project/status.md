---
title: Current status
description: Current NosoGraph release, maturity, repository metrics, and supported local research surfaces.
---

# Current status

**NosoGraph v0.3.0 · Public Alpha · 2026-12-07** (backlog reconciled 2026-11-30 at `master` `271bdca73`; see [issue #96](https://github.com/AdamEddahmouni/nosograph/issues/96))

NosoGraph is open-source research software for connecting biomedical knowledge, evidence, and provenance. It is for research use only, not medical advice, diagnosis, or clinical decision support. Live documentation is whatever SHA GitHub Pages currently serves from `master`; **GitHub Pages is documentation, not the FastAPI app**. The dashboard is local or self-hosted. There is **no hosted public demo**. Community/patient posting is not implemented.

## Repository snapshot

| Metric | Value | Kind |
|---|---:|---|
| Discoverable modules | 10,404 | full-corpus (`Disease.list_all()`) |
| On-disk module directories | 10,406 | full-corpus (includes 2 blocked slugs) |
| Harvest catalog entries | 10,391 | full-corpus (`disease_registry.json`) |
| Strict L2-validated modules | 88 | **n=500 sample** |
| L3 curated literature consensus (sample) | 2 | **n=500 sample** (`ad`, `acute_myeloid_leukemia`); hand-curated gene list, study accessions not recorded |
| L3 consensus membership | 23 | full-corpus (`CURATED_CONSENSUS_DISEASES`); curated literature consensus |
| Reference modules | 6 | full-corpus |
| CI-validated modules | 8 | full-corpus; hosted CI `--strict` |
| Registered pipeline adapters | 25 | full-corpus (`list_modules()`) |
| Offline tests selected at HEAD | 3,334 | snapshot (re-collected 2026-12-15; not a merge-gate integer) |

Authoritative file: [`public-status.yaml`](../generated/public-status.yaml). Regeneration: `python scripts/refresh_public_status.py`. Harvest drift: `python scripts/check_registry_harvest.py`. Definitions: [coverage](../data/coverage.md).

Registry breadth is not curation depth. L2=88 is not “88 of 88 of the whole registry.” The retired “40+ pipelines” slogan mixed unregistered packages with adapters.

## Capability maturity

| Surface | State | Use it for |
|---|---|---|
| `nosograph` CLI | `STABLE` | Task-oriented local exploration and validation. |
| FastAPI API + dashboard | `BETA` | Local / self-hosted research interfaces. **Not** on GitHub Pages. |
| Evidence Explorer | `PUBLIC_ALPHA` | Read-only claim → evidence → provenance → source inspection (needs imported store). |
| Evidence Workspace | `BETA` | Multi-source evidence, claims, and ranked research hypotheses. |
| NosoGraph Compare | `BETA` | Deterministic 2–5-condition comparison with explicit missingness and exports. |
| Literature mining | implemented | Adapter + PubMed/Europe PMC connectors; not a separate “intelligence product.” |
| Open Targets synchronization | `EXPERIMENTAL` | A limited vertical sync slice and dry-run workflow. HPOA and MONDO are also registered sync sources; hosted dry-run proof exists only for Open Targets. |
| `DEMO_MODE` | implemented, default off | Local opt-in read-only mode with fail-closed safety controls (PR #116). **Not deployed.** |
| Public hosted demo | `PLANNED` | Not deployed. No public app URL. |
| Optional LLM enrichment | `EXPERIMENTAL` | Not required for deterministic core workflows. |
| FHIR / OMOP | `NOT_IMPLEMENTED` | No interoperability implementation. |
| Phenopacket export | `EXPERIMENTAL` | Disease-level phenotype evidence export (`biomed phenopacket`); Phenopacket-aligned, not schema-conformant, and never patient records. |
| PyPI package | `NOT_IMPLEMENTED` | Install from source. |

Maturity describes NosoGraph implementation state. Source maturity is tracked separately in the [source matrix](../data/sources.md).

## Continue

- [What is NosoGraph?](../getting-started/what-is.md)
- [Installation](../getting-started/install.md)
- [Evidence Explorer](../using/evidence-explorer.md)
- [Compare](../using/compare.md)
- [Roadmap](roadmap.md) and [current releases](releases.md)
