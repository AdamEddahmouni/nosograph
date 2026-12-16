# NosoGraph Roadmap

Status key: **STABLE** | **BETA** | **EXPERIMENTAL** | **PROTOTYPE** | **PLANNED** | **NOT_IMPLEMENTED**

Use these labels honestly: **implemented** (code on `master`), **tested**, **CI-enforced**, **merge-blocking**, **documented**, **deployed**, **publicly available**. Related code existing is not “done.”

## Current release (v0.3.0 — beta gate preparation)

Released 2026-12-07 (MINOR; public alpha). Included in v0.3.0:

- [x] Tier-gated Atlas filters with explicit curation labels across the Atlas browser and disease picker (#139)
- [x] Disease-level phenotype evidence export, evidence-coverage inspection, identifier audits, evidence-density gates, MONDO/HPOA sync-source registration, and RA ClinVar provenance (#134)
- [x] Local demo safety package: snapshot-backed `DEMO_MODE`, the `demo` CLI, and the Compose demo profile (#109)
- [x] Public documentation website redesign and visual-system revamp (#54, `005d447c4`)
- [x] mypy ratchet expanded to 295 files; all tracked runtime modules outside the generated scaffold registry type-check (#115)
- [x] chromadb CVEs and code-scanning alerts resolved; certifi/Pillow/urllib3 advisories remediated (#97, #120, #132)

## Previous release (v0.2.1 — stabilization)

Included in v0.2.1 (2026-08-22; backward-compatible stabilization patch):

- [x] Timezone-aware UTC timestamps (async queue, hypothesis agent, dossier flow) with compatible filename tokens
- [x] Open Targets ingestion hardening (optional phase normalization, UUID snapshot typing)
- [x] Compare V2 persisted-status validation at the storage boundary
- [x] mypy ratchet extended to the recently shipped stabilization surfaces
- [x] Technical-debt ledger refreshed with a prioritized active backlog

Included in v0.2.0 (2026-08-22):

- [x] Deterministic Compare V2 cohorts of 2–5 diseases
- [x] Phenotype, gene, pathway, treatment, and evidence-coverage dimensions
- [x] Explicit `NOT_RECORDED` versus `KNOWN_ABSENT` semantics and curation warnings
- [x] Shared, distinct, and missing-data product panels
- [x] Evidence Explorer drill-down and deterministic JSON/Markdown exports
- [x] API, golden export, accessibility, and Playwright live-seam coverage

Included in the v0.1.0 baseline (2026-08-22; originally developed on the legacy v2.4.0 prototype line):

- [x] Evidence Explorer (claim → evidence → provenance → source workflow)
- [x] Evidence Quality Model (ADR-001 structured dimensions)
- [x] Playwright reliability fixes and hosted browser proof
- [x] Claim/evidence API enhancements (pagination, filters, related claims)

Shipped in v2.3.0 (2026-08-21):

- [x] Disease-general core (explicit disease selection, identifier resolution)
- [x] Canonical `nosograph` CLI alias (legacy `med-research` retained)
- [x] Batch strict validation and curation tiers
- [x] NosoGraph Compare initial vertical slice (engine + API + dashboard panel)
- [x] Claim/evidence/provenance API traceability (golden trace)
- [x] Source-sync framework + Open Targets dry-run (hosted workflow proven)
- [x] P1-0 hosted CI baseline

**Maturity:** PUBLIC_ALPHA · ~10,404 discoverable modules, mostly scaffolds ≠ deep curation. Public L2=88 / L3=2 are an n=500 sample.

Internal assessment: [Post-v2.3 roadmap assessment](docs/audits/post-v2.3-roadmap-assessment.md) · Engineering plan: [P2 master plan](docs/roadmaps/p2-master-plan.md) · Current sprint: [December 2026 sprint plan](docs/roadmaps/sprint-2026-12-plan.md)

Backlog reconciliation (2026-11-30, `master` `271bdca73`): PR #134 merged and PR #116 was auto-closed by that merge. Issues #33, #55, #59, #61, #64, #65, #67, and #69 are closed with code/commit evidence; #62, #63, #70, and #71 are partially landed and remain open pending their full acceptance criteria. See the reconciliation note on [issue #96](https://github.com/AdamEddahmouni/nosograph/issues/96). Current repository version is 0.3.0 (v0.3.0 released 2026-12-07); nothing is published to PyPI yet.

---

## Now (P2 Wave 1–2 — Evidence-Native Research Experience)

**Theme:** Make evidence traceability and disease comparison visible, usable, and exportable.

| Item | Target release | Status |
|------|----------------|--------|
| Evidence Explorer (claim → evidence → provenance → source) | v0.1.0 | INCLUDED_IN_V0.1.0 (implemented, tested, documented; needs a local biomedical store) |
| Evidence Quality Model (structured dimensions) | v0.1.0 | INCLUDED_IN_V0.1.0 (code + heuristics; ADR-001 file is still missing) |
| Playwright / UI reliability fixes | v0.1.0 | INCLUDED_IN_V0.1.0 (hosted slow suite, not merge-blocking) |
| NosoGraph Compare V2 | v0.2.0 | RELEASED_IN_V0.2.0; UI, exports, drill-down, API, and Playwright coverage complete |
| Tier-gated Atlas navigation | v0.2.0 | IMPLEMENTED (#62, PR #139) — formal display tiers (scaffold / L0–L3 / CI-validated / blocked) in the Atlas browser and the nav disease picker, curated-first default sort, keyboard-operable tier filters, and API/static/browser coverage |

---

## Next (P2 Wave 3–4)

| Item | Status |
|------|--------|
| Public read-only demo (`DEMO_MODE`, safe dataset) | `DEMO_MODE` + fixture snapshot builder / `nosograph demo` **implemented** for local/self-host (default off), with fail-closed read-only safety controls (PR #116). Compose **`demo`** profile documented. **Not deployed** — no hosted public app (#68). |
| Source sync expansion (HPOA, MONDO, ClinicalTrials.gov) | HPOA and MONDO are now **registered sync sources** with checksum/diff logic; hosted dry-run proof still exists only for Open Targets. Full lifecycle support (#70, #71) and ClinicalTrials.gov (#72) remain PLANNED |
| Phenopacket export prototype | PLANNED / `NOT_IMPLEMENTED` |
| Python SDK (OpenAPI-generated) | PLANNED |
| Literature intelligence foundation | **Implemented** as `literature_mining` + workspace PubMed connectors (tested in unit/integration as applicable). Productized “intelligence layer” still PLANNED. |
| Deep reference disease curation (L3) | Consensus membership **23** (code). Public L3=2 is an n=500 sample. Full-corpus L3 depth still PLANNED. |

---

## Later (P2 Wave 5 / P3)

| Item | Status |
|------|--------|
| Contradiction engine (contextual disagreement) | PLANNED |
| Knowledge-gap engine | PLANNED |
| Research Workbench (full investigations) | PLANNED (Evidence Workspace is a precursor) |
| Temporal disease trajectories | PLANNED |
| Computational model registry | NOT_IMPLEMENTED |
| Package rename (`med-research` → `nosograph` on PyPI) | PLANNED before v1.0.0; PyPI name/sunset **not decided** |
| Official NosoGraph logo & public documentation site | INCLUDED_IN_V0.1.0 (MkDocs on GitHub Pages — **docs only**, not the app) |
| GitHub Discussions Q&A | GitHub Discussions **enabled**. In-product community posting **NOT_IMPLEMENTED**. Seed copy still PLANNED as a product surface. |

---

## Engineering hygiene (ongoing, not the product roadmap)

| Item | Status |
|------|--------|
| mypy ratchet | **Implemented, CI-enforced, and merge-blocking** via the `Tests` aggregator `needs:` list (`make typecheck` job, strict Makefile file-list). Not a separate ruleset required check; required PR approvals remain **0**. Issue #55 tracker may still be open. |
| Automated SPDX license report in CI | **Completed and CI-enforced** (security job, required by `Tests` aggregator). GitHub issue #59 may still be open as a tracker leftover. |
| PyPI publish workflow | PLANNED (#60). Neither `med-research` nor `nosograph` is published. |
| CodeQL | Explicit `.github/workflows/codeql.yml` (python + javascript-typescript) merged in #175 after default setup was disabled; green on its PR and two consecutive `master` pushes. Not a ruleset required check. |
| Secret scanning / push protection | Documented as enabled in maintainer notes. **Not re-verified** here (GitHub API returned null / 403). Not changed. |
| Required PR approvals | Ruleset `master protection` requires **0** approvals (not 1). Docs below match the ruleset; repository settings were **not** changed. |

---

## Long term (P3 — not near-term)

| Item | Status |
|------|--------|
| FHIR Evidence resource export | NOT_IMPLEMENTED |
| OMOP concept mapping | NOT_IMPLEMENTED |
| Hosted SaaS / enterprise SSO | NOT_IMPLEMENTED (see [commercialization boundaries](docs/architecture/commercialization-boundaries.md)) |
| Stripe billing | NOT_IMPLEMENTED |

---

## Beta criteria (PUBLIC_ALPHA → PUBLIC_BETA)

Measurable gates before beta promotion:

- Public read-only demo **live** with `DEMO_MODE` (**not** merely the flag existing in source)
- Evidence Explorer usable on ci_validated diseases
- Compare V2 workflow with exports and explicit missingness
- Required CI green; Playwright slow suite ≥90% pass — **measured 2026-12-06: 54/54 (100%), three consecutive serial runs** of `pytest tests/ -m "browser and not network" -n 0` on the Windows dev host (126s / 225s / 139s); hosted CI re-measures via the `Browser tests` job
- ≥2 source-sync hosted dry-run proofs
- Tier semantics visible on all product surfaces

---

## Disease curation expansion

Contributor-driven — not pre-complete. See [docs/disease-curation.md](docs/disease-curation.md).

Target: grow L2/L3 corpus via validated PRs, not bulk auto-promotion of scaffolds.

**v2.3.0 sampled baseline:** 88 L2 modules passed strict validation in an n=500 sample; discoverable size (~10,404) ≠ curation depth. See [coverage](docs/data/coverage.md).

---

## Completed (v2.2.x – v2.3.0)

- [x] Public-readiness documentation and Apache-2.0 licensing
- [x] Honest disease tier messaging
- [x] Architecture and legal doc set
- [x] GitHub repository at `AdamEddahmouni/nosograph`
- [x] P1 core expansion (validation, compare slice, source sync, nosograph CLI)

---

## Out of scope

- Clinical decision support products
- PHI / EHR ingestion
- Full 10k scaffold manual curation
- Autonomous hypothesis publication without human review
