---
title: Glossary
description: Definitions for NosoGraph's shared vocabulary across data, evidence, provenance, curation, and product surfaces.
---

# Glossary

This page defines the vocabulary NosoGraph uses in its documentation, API, and
dashboard. On other pages, the first occurrence of a term links back here, so a
word that looks precise never has to be taken on faith.

Definitions describe research and software concepts. They are not clinical
judgments, and a term appearing in a result does not make that result medical
advice.

<div class="ng-glossary-toolbar" data-ng-glossary-toolbar hidden>
  <div class="ng-glossary-filter-row">
    <label class="ng-glossary-filter-label" for="ng-glossary-filter">Filter terms</label>
    <input type="search" id="ng-glossary-filter" class="ng-glossary-filter" data-ng-glossary-filter placeholder="Filter by term or definition…" autocomplete="off" aria-describedby="ng-glossary-filter-help">
  </div>
  <p class="ng-glossary-hint" id="ng-glossary-filter-help">Matches term names and definitions. Without JavaScript every term is listed below.</p>
  <p class="ng-glossary-count" data-ng-glossary-count role="status" aria-live="polite"></p>
  <nav class="ng-glossary-alpha" data-ng-glossary-alpha aria-label="Jump to a term by first letter"></nav>
</div>

<div class="ng-glossary-index" data-ng-glossary-index></div>

## CI-validated {: #term-ci-validated }

A disease module that passes NosoGraph's strict validation suite in continuous
integration. CI-validated is one of the formal display tiers in the corpus
browser and disease picker, alongside scaffold, L0–L3, and blocked. It describes
repository validation, not clinical validity.

## Claim {: #term-claim }

A typed subject–predicate–object assertion stored in the biomedical graph, such
as a condition associated with a phenotype or a gene. A claim records a
relationship; it is not automatically proof that the relationship is true,
causal, or clinically useful. [Evidence](evidence.md) attaches to a claim with a
direction where one is recorded.

## Command palette {: #term-command-palette }

The `Ctrl`/`⌘`+`K` dialog in the dashboard that jumps to sections, research
tools, actions, and diseases. Matching is fuzzy, results are grouped, and recent
commands are remembered per browser. It is a navigation surface only; it does
not change what the dashboard computes.

## Compare V2 {: #term-compare-v2 }

The deterministic workflow for comparing two through five conditions across
phenotype, gene, pathway, treatment, and evidence-coverage dimensions. It
reports shared, distinct, and missing data with explicit `PRESENT`,
`KNOWN_ABSENT`, and `NOT_RECORDED` states, plus reproducible JSON and Markdown
exports. It does not diagnose, rank clinical likelihood, or recommend
treatment.

## Condition Explorer {: #term-condition-explorer }

The dashboard section for searching conditions by label or synonym and opening
their claims, hierarchy context, and evidence links. It works on whatever
condition data has been imported into the local biomedical store.

## Coverage {: #term-coverage }

What a dataset, disease module, or comparison actually records for a condition
or dimension, including explicit gaps. Breadth of listing is not curation
depth: a large registry can still have sparse evidence coverage.

## Curation level (L0–L3) {: #term-curation-level }

The readiness labels for a disease module: L0 for scaffold gaps (missing
knowledge-graph JSON), L1 when the graph exists but configuration is
incomplete, L2 for a strict validation pass (pipeline-ready), and L3 for
hand-curated literature consensus. A higher level means more curation and
validation, not that the disease content is clinically established.

## Curation state {: #term-curation-state }

The deterministic classification of how a disease module was produced:
`generated` (it carries a generator marker), `curated` (a CI-validated module
without a generator marker), or `unknown` (the repository has no record of how
it was produced). NosoGraph reports `unknown` rather than guessing.

## Curation tier {: #term-curation-tier }

The formal display label that combines readiness and curation state for the
corpus browser and pickers: scaffold, L0–L3, CI-validated, or blocked. Tier
labels make it visible that discoverable modules are not equivalent to deeply
curated ones.

## CURIE {: #term-curie }

A compact URI identifier written `prefix:local_id`, such as `MONDO:0007915` or
`HP:0001250`. CURIEs name ontology entities across sources without embedding a
full URL.

## Demo mode {: #term-demo-mode }

A read-only deployment configuration (`DEMO_MODE`) that serves a fixed dataset
and blocks writes for public demonstration. The flag and its safety controls
are implemented for local or self-hosted use, but no hosted public demo is
deployed. Research software in demo mode is still not medical advice.

## Entity {: #term-entity }

A node in the knowledge graph, such as a condition, gene, drug, pathway, or
phenotype. Claims connect entities, and the same entity is identified by a
[CURIE](#term-curie) where an ontology defines one.

## Evidence {: #term-evidence }

A source-linked record attached to a claim that provides context for inspection
and may carry a direction. The [canonical evidence reference](evidence.md)
defines the direction vocabulary and its interpretation limits.

## Evidence direction {: #term-evidence-direction }

How a stored evidence record relates to its claim: `SUPPORTS`, `CONTRADICTS`,
`INCONCLUSIVE`, or `UNASSERTED`. Direction is not a truth verdict and not a
confidence score; supporting and contradicting records can coexist.

## Evidence Explorer {: #term-evidence-explorer }

The dashboard section that follows condition → claim → evidence → source →
provenance. It offers direction, species, and sort filters, related claims,
provenance context, and links to source metadata where available.

## Evidence quality {: #term-evidence-quality }

Structured, inspectable dimensions recorded per evidence record: species
context, study design, sample size, replication, effect direction, statistical
quality, directness, source quality, recency, human review, and contradiction
burden. Values default to `unknown` rather than being invented, and NosoGraph
deliberately avoids a single opaque score.

## Evidence Workspace {: #term-evidence-workspace }

The dashboard section for asking a research question about a disease, ranking
candidate drugs and targets, and reviewing saved runs, alerts, trends, and an
evidence graph. Saved state and review actions require a researcher session.

## HPO {: #term-hpo }

The Human Phenotype Ontology: standardized phenotype terms with a hierarchy,
used to describe disease features. NosoGraph imports HPO terms and respects
their upstream license.

## HPOA {: #term-hpoa }

The HPO annotation distribution: disease-to-phenotype annotations. NosoGraph
joins them to MONDO through exact published mappings only, so an annotation is
never guessed onto a disease.

## Hypothesis {: #term-hypothesis }

A candidate explanation produced by a pipeline or the workspace, carrying its
method, inputs, supporting and contradictory evidence, confidence, known gaps,
and review status. Hypotheses stay separate from the canonical claim graph
until a human reviews them.

## Knowledge graph {: #term-knowledge-graph }

The connected store of entities, typed claims, evidence, and provenance that
the dashboard and API query. A relationship appearing in the graph means it was
recorded, not that it is proven or causal.

## Known absent {: #term-known-absent }

A Compare state for an entity–dimension cell where a current assertion
explicitly records the entity as negated for a condition
(`qualifiers.negated=true`) and no positive assertion exists. It is different
from [not recorded](#term-not-recorded) and is never inferred from empty data.

## Missingness {: #term-missingness }

The explicit treatment of absent data. NosoGraph distinguishes `NOT_RECORDED`
(the dataset is silent) from `KNOWN_ABSENT` (an explicit negation is recorded).
Empty data is never silently treated as a negative finding.

## MONDO {: #term-mondo }

The Mondo Disease Ontology: the disease identifier space and hierarchy
NosoGraph uses for conditions, with CURIEs such as `MONDO:0007915`. MONDO is
redistributable under CC BY 4.0; cite it when reusing identifiers.

## Not recorded {: #term-not-recorded }

A Compare state meaning no current positive or negated assertion exists for an
entity–dimension cell. It says the dataset is silent, not that the entity is
absent from the disease; `NOT_RECORDED` cells are deliberately non-clickable
because there is no assertion to inspect.

## Ontology {: #term-ontology }

A controlled vocabulary plus the relationships between its terms, giving
entities stable identifiers and hierarchy. MONDO and HPO are ontologies; a
[CURIE](#term-curie) names one of their terms.

## Open Targets {: #term-open-targets }

An external target–disease evidence platform that NosoGraph can import as a
source. Its associations are one evidence input among several and carry their
own provenance and integration maturity.

## Phenopacket {: #term-phenopacket }

A GA4GH Phenopacket: a standard research record for phenotype, disease, and
interpretation data. NosoGraph has a prototype export that keeps missing fields
explicit as `NOT_RECORDED` rather than inventing values.

## Provenance {: #term-provenance }

The record of how a result or claim reached the local store: source identity,
snapshot or version context, import or transformation path, and stable
identifiers or fingerprints. Provenance supports traceability; it does not
certify scientific correctness.

## Research run {: #term-research-run }

A saved execution of the workspace or a comparison with its inputs, outputs,
and provenance, replayable by identifier. Saved runs let you compare results
over time without re-running the computation.

## Scaffold {: #term-scaffold }

An auto-generated disease module (directory and starter files) with little or
no curated content. Scaffolds make the registry broad; they are not evidence
that a disease is well understood or validated.

## Snapshot {: #term-snapshot }

A versioned or dated local view of an imported resource, activated when an
import succeeds. Provenance records which snapshot a claim or comparison came
from so results can be reproduced.

## Source {: #term-source }

The upstream resource or adapter a record came from, such as MONDO, HPOA, Open
Targets, or a workspace upload. Each source has its own license, integration
maturity, and failure modes; source identity is not a quality guarantee.
