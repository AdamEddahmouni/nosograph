# Sprint plan — Release unblock and beta gate

**Sprint window:** 2026-12-07 (Mon) → 2026-12-18 (Fri) · 10 working days
**Baseline:** `master` @ `f3aae3f46`, package `0.2.1`; at measurement the tree was
clean except untracked `.pytest_tmp5/` (this plan adds itself and a `ROADMAP.md`
edit)
**Owner:** project owner (director) · **Lead:** engineering agent
**Status:** proposed — see §12 (decisions) and §13 (owner actions) before D1

---

## 0. Handoff contract — read this first if you are the executing agent

NosoGraph is a research platform for evidence-linked disease knowledge: a Python
package (`med-research`, import path `med_research`, version `0.2.1`, public
alpha), a FastAPI app with a vanilla-JS dashboard served locally, and a MkDocs
documentation site on GitHub Pages (docs only, never the app). About 10,400
disease modules exist, but most are generated scaffolds rather than curated
science; `ROADMAP.md` is the authority on what is actually shipped. This plan
assumes you can read that repository at its root.

This document is the complete specification. You do not need any other
conversation, ticket, or briefing to execute it. Task IDs (`W1-R3`, `W4-F2`, …)
are the unit of work; the schedule in §6 is the order; §9 holds the gates; §11
is the definition of done.

### 0.1 Your job

Execute the task table in §5 in the order given by §6, verify each task with its
stated command, and keep §17's sprint log current. You own delivery. You do not
own scope: if a task's premise turns out to be false, record that in the log and
propose the correction in your daily report — do not silently redefine the task
to something that happens to be true.

### 0.2 Environment facts that will otherwise cost you an hour

This checkout is on **Windows with Git Bash**. These are observed, not assumed:

| Fact | Consequence |
|---|---|
| `make` is **not installed** | Run each target's underlying command (table below). Do not report a gate as run because the Makefile describes it. |
| `mypy` on `PATH` belongs to an unrelated venv | Always use `.venv/Scripts/python.exe -m mypy …`, never bare `mypy` |
| Windows Python resolves `/tmp` as `C:\tmp` while Git Bash maps `/tmp` elsewhere | Pass `"$(cygpath -w /tmp/file)"` to Python, or the file is silently "not found" |
| `.env.example` starts with a UTF-8 BOM | `set -a && . ./.env` prints one harmless `#: command not found`; ignore it, do not "fix" it in this sprint |
| `gh` is authenticated as the repo owner | It is the only supported way to read run logs and PR state |
| Playwright browsers may be absent | `G4` is "not run" until `python -m playwright install chromium` succeeds — never reported as passed |

**Make target → command on this host**

**Global rule:** wherever this document writes `make X`, run the row for `X`
below. `make` is not installed here, so a literal `make …` invocation is a failed
gate, not a shortcut.

| Target | Run |
|---|---|
| `lint` | `.venv/Scripts/python.exe -m ruff check src tests` |
| `lint-fix` | `.venv/Scripts/python.exe -m ruff check src tests --fix` |
| `typecheck` | `sed -n '/^typecheck:/,/^$/p' Makefile`, then run that exact `mypy` invocation (the ratchet is an explicit file list — do **not** substitute `mypy src/`) |
| `test-offline` | `.venv/Scripts/python.exe -m pytest tests/ -m "unit and not network and not slow" -q --tb=short` |
| `test-browser` | today: three hardcoded files (`test_dashboard_a11y_browser.py`, `test_evidence_workspace_browser.py`, `test_evidence_explorer_ui.py`); after `W4-F1`: `.venv/Scripts/python.exe -m pytest tests/ -m "browser and not network" -n 0 -q --tb=short` |
| `lock` | `.venv/Scripts/python.exe -m piptools compile --output-file=requirements-lock.txt requirements.in` then `… --output-file=requirements-dev-lock.txt requirements-dev.in -c requirements-lock.txt` |
| `lock-check` | the two `piptools compile --quiet --dry-run` calls, then `scripts/lock_verify.py --compare-locks requirements-dev-lock.txt` |
| `lock-verify` | `.venv/Scripts/python.exe scripts/lock_verify.py` |
| `ci-local` | `sed -n '/^ci-local:/,/^$/p' Makefile`, then run its lines in order — but replace `$(MAKE) lock-check` (line 5) with the three `lock-check` commands above, because `$(MAKE)` is not shell |

**Precondition:** `gh` is authenticated with write access to
`AdamEddahmouni/nosograph`. If either is missing, that is an owner action — stop
and ask (§13); do not work around it.

### 0.3 Non-negotiable rules

1. **One task, one branch, one PR.** Conventional Commits. Before every push:
   `python scripts/check_commit_messages.py --range <base>..HEAD`.
2. **Never** force-push, rewrite shared history, delete branches, or revert
   someone else's work.
3. **Never merge to `master` or tag a release without the owner's explicit
   approval** (§13 items 2 and 4). Opening the PR is your job; merging is not.
4. **Never weaken a check to make it pass**: no skipped required checks, no
   warning filters, no retry decorators, no loosened assertions, no
   `continue-on-error`. If a gate fails for a reason outside your control,
   report it as failed with evidence (`W1-R1` step 4 is the one sanctioned exception and
   it requires the owner's sign-off).
5. **No spend, no new services, no repository-settings changes** — except the owner actions listed in §13. No paid tiers,
   no trials with a card, no SaaS integrations, no new Dependabot automation.
6. **Do not commit** generated databases, snapshots, `dist/`, caches, or any
   secret. The demo snapshot's manifest is committed; the `.sqlite3` is not.
7. **Preserve unrelated local state.** The untracked `.pytest_tmp5/` directory is
   not yours; leave it alone.
8. **Record, do not remember.** Every decision, drift, and cut goes in the
   sprint log the same day (§17).

### 0.4 Escalate to the owner, then stop that thread

- Any action in §13 (PAT, secret, deploy, tag).
- Any irreversible or outward-facing step: pushing a tag, publishing a release,
  deploying, changing a ruleset.
- A discovered security issue (secret in a diff, vulnerable dependency, exposed
  endpoint). Report it; do not "fix" it in an unrelated PR.
- A task whose premise is false in a way that changes the sprint's shape.
- Two consecutive failed attempts at the same gate with different causes.

### 0.5 Daily protocol

Append one block per working day to `docs/audits/sprint-2026-12-log.md` in the
§17 format, then report to the owner in five lines: what landed (with PR
numbers), which gates passed **with their exit status or measured number**,
what you discovered, what you cut or added, and the single most important thing
next. Day 5 and day 10 are checkpoints: on D5 apply the §6 cut decision, on D10
run §11 end to end.

### 0.6 Kickoff prompt (paste this to start the sprint)

```text
Read docs/roadmaps/sprint-2026-12-plan.md in full. It is the specification for
this sprint; §0 is your contract. Execute it in the §6 order, starting with W0
and W1-R1, and do not start W5 (stretch) before the D5 checkpoint.

Rules that override any habit: one task per PR with Conventional Commits; never
merge to master or tag a release without my explicit approval; never weaken a
check to make it pass; no new services or spend; `make` is absent on this host,
so use the command map in §0.2; record every day in
`docs/audits/sprint-2026-12-log.md` before you report.

Report each day in five lines: landed, verified (with exit status or number),
discovered, cut/added, next. Stop and ask me for the §13 owner actions when you
reach D1 (PAT), D6 (Heroku), and D10 (release approval). Start now.
```

---

## 1. Sprint goal

> **Make the project releasable and put the first two public-beta gates on the
> board: a live read-only demo, and a measured Playwright reliability number.**

Three outcomes, each with a one-sentence test:

| # | Outcome | Test |
|---|---------|------|
| O1 | Release machinery is truthful | A merge to `master` opens a release PR, and CodeQL stops reporting a false red |
| O2 | The 204 commits merged since `v0.2.1` become a reviewable release | `v0.3.0` is tagged with a changelog that accounts for all 23 merges since `v0.2.1` |
| O3 | Beta gate items 1 and 4 are moved | The demo answers `/api/ready` on a public URL, and a Playwright pass rate is recorded against the ≥90% gate |

---

## 2. Why this sprint, and not the feature roadmap

Five measurements decide the ordering:

1. **204 commits and 23 merges** have landed since `v0.2.1`, while
   `CHANGELOG.md` `[Unreleased]` contains **one** bullet. The gap between what
   is merged and what is described grows every week.
2. **Release Please has failed on every sampled `master` push** (`dc56cc48d`
   2026-12-01 → `f3aae3f46` 2026-12-05; 4 of 4 in the run window read for this
   plan), so no release PR has been produced for any of them. That failure is
   systemic and token-driven.
3. **CodeQL ("Push on master") failed at `HEAD`** with the identical error
   string — but it **succeeded on the two preceding pushes** (`8b6a9f46f`,
   `5cdfb9ba0`) and on the *scheduled* run of the same commit `f3aae3f46`
   (21:02Z, against the 16:23Z push). So it is intermittent, not permanently
   red. Same code, same workflow, different trigger and timing: shared-quota
   contention is the leading hypothesis, not an established cause, and W1-R1
   starts by testing it.
4. **10 dependabot PRs are open**, the oldest not updated since 2026-10-31; one has
   failing checks and one is a major-version migration.
5. **The public demo is code-complete and CI-validated but has never been
   served**; Playwright reliability is a published beta criterion with no
   measured baseline recorded anywhere in the repository.

Every remaining roadmap feature (contradiction engine, knowledge-gap engine,
SDK, FHIR/OMOP, MCP server) is gated behind promoting `PUBLIC_ALPHA` to
`PUBLIC_BETA`. That promotion is gated behind exactly these five things. Adding
features first grows a backlog that still cannot ship.

---

## 3. Verified baseline

Everything in this plan is anchored to a measurement taken on 2026-12-06
against `master` @ `f3aae3f46`. Re-run §9/G0 on D1 and record any drift in the
sprint log before starting work.

| Fact | Measured value | How verified |
|---|---|---|
| Branch / HEAD | `master` @ `f3aae3f46`; at measurement clean except untracked `.pytest_tmp5/`. This plan adds one untracked file and modifies `ROADMAP.md` | `git status --short --branch` |
| Package version | `0.2.1` | `pyproject.toml:7`, `.release-please-manifest.json` |
| **Next version (repo policy)** | **`0.3.0` — MINOR**, 175 commits parsed | `scripts/next_release.py --range v0.2.1..HEAD` |
| Commits / merges since `v0.2.1` | 204 / 23 | `git rev-list --count v0.2.1..HEAD`, `git log --grep` |
| `CHANGELOG.md` `[Unreleased]` bullets | 1 | `CHANGELOG.md` |
| Open issues | 43 | `gh issue list` |
| Open PRs | 13 — 10 dependabot, #41 docs, #136 draft, #144 fix | `gh pr list` |
| Unit tier size | **2,934** tests collected of 3,071 (137 deselected) | `pytest tests/ --collect-only -m "unit and not network and not slow"` |
| Test markers defined | `slow`, `browser`, `unit`, `integration`, `network` — **no `live`** | `pyproject.toml:120-126` |
| Required gate on HEAD | `Tests` ✅ | `gh run list --branch master` |
| Red workflows on HEAD | `CodeQL` ❌ (intermittent), `Release Please` ❌ (every push) — same error string, not the same reliability | `gh run view` |
| Same commit, different trigger | scheduled CodeQL on `f3aae3f46` ✅ at 21:02Z vs push CodeQL ❌ at 16:23Z | `gh run list --branch master` |
| CodeQL matrix | python, javascript-typescript, actions — all three fail | `gh run view 47541756649` |
| Failure string (both) | `API rate limit exceeded for installation` | CodeQL job log; Release Please annotation |
| Demo components present | `Dockerfile.demo`, `docker-compose.demo.yml`, `web/demo_mode.py`, `scripts/build_demo_snapshot.py`, CI `compose-validation` job, `/api/ready` at `web/routers/system.py:124` | files + runbook |
| Demo deployment state | never served; "No public URL is live until a hosted smoke test passes" | `docs/deployment-demo.md:3` |
| Dependabot policy | weekly Mon; pip limit 5, actions limit 3; only dev-dependencies grouped | `.github/dependabot.yml` |
| Release authority conflict | `scripts/next_release.py` says Release Please is authoritative; `RELEASING.md` documents the manual checklist as primary | both files |

**Interpretation of the two red workflows.** Both carry the same string,
`API rate limit exceeded for installation`, which is a GitHub App installation
quota error rather than a defect in repository code. They are not equally
broken: Release Please fails on every push (systemic), while CodeQL fails about
one push in three and succeeds when it runs alone or on schedule
(intermittent). For CodeQL the log shows
`Failed to gather information for telemetry … Will skip sending status report`,
i.e. the analysis ran and the status/telemetry step failed the job. For Release
Please it is a hard failure in the action's own API calls. The shared error
string makes simultaneous-workflow contention the leading hypothesis — several
workflows hitting one installation's quota in the same minute — but the first
job of W1-R1 is to test that, not to assume it.

---

## 4. Capacity model and cut line

| Track | Availability | Planned load |
|---|---|---|
| Lead (W0, W1, W3-E1, W4) | 10 d | 8.0 d |
| Parallel subagent (W2, W3-E2/E4/E5, W6) | ~6 effective d | 7.0 d |
| Project owner | 30 min/day + 2 deploy blocks + 1 release approval | ~1.5 h total |

**Slack: +2.0 d on the lead track, −1.0 d on the parallel track.** The asymmetry
is deliberate: the lead absorbs up to one day of the parallel track's overflow
in the D9/D10 window, where it is otherwise waiting on CI. Past that, `W6-3`
and `W2-D5` are dropped (cut line below). A plan that only fits by assuming no
interruption is not a plan.

The parallel track is *file-disjoint* from the lead's (tests, docs, lock files)
and is serialized where it is not: every dependency merge lands before the
release PR opens on D5, because both touch `pyproject.toml` and the lock files
(§7).

**Cut line, in order (first cut first), with the residual risk of each cut:**

1. `W5-G1/G2/G3` (debt) — accepted: the ledger still lists them as open.
2. `W6-3` (issue triage) — accepted: the 7 contributor issues stay as they are.
3. `W2-D5` (dependabot grouping) — accepted: next week's PR count stays high.
4. `W2-D4` (stale trackers) — accepted: two stale issues remain open.
5. `W6-1/W6-2` (docs tail) — accepted: #41 and #66 stay open one more sprint.
6. `W4-F2` narrowed to the single worst flake — accepted: the ≥90% gate is still
   reported against a measured number, even if it misses the target.

**Never cut:** `W0`, `W1-R1`, `W1-R3`, `W1-R4`, `W4-F1`, or any gate in §9.
Cutting a *gate* is not scope reduction; it means shipping unverified.

---

## 5. Workstreams

Effort is engineer-days. `[owner]` marks work only the repository owner can do.
Every task ships as one PR (Conventional Commits), unless marked docs-only.

### W0 · Baseline lock (0.5 d) — D1

| ID | Task | Done when | Verify |
|---|---|---|---|
| W0-1 | Record the §3 table against the live checkout; note any drift | Sprint log `docs/audits/sprint-2026-12-log.md` opened with the D1 snapshot | see §9/G0 |
| W0-2 | Confirm the local gate is honest: the `ci-local` sequence green on a clean tree | Exit 0 recorded with duration | `ci-local` row in §0.2 |
| W0-3 | Confirm the typecheck ratchet is green at its current file list | Exit 0 | `typecheck` row in §0.2 |

**Skills/tools:** `verification-before-completion` [active], `git-workflow-and-versioning` [active].

---

### W1 · Release integrity (P0, 3.75 d)

#### W1-R1 · Fix the shared CI rate-limit failure (1.0 d)

- **Evidence:** §3 — Release Please has failed on every sampled `master` push; CodeQL failed at `HEAD` but succeeded on the two preceding pushes and on the scheduled run of the same commit. Both carry `API rate limit exceeded for installation`.
- **Do, in this order:**
  0. **Diagnose before curing.** Compare the CodeQL runs that passed with the one that failed: how many workflows started in the same minute, trigger, and job count. Write the comparison in the sprint log. The quota-contention hypothesis in §3 is the leading explanation, not an established fact; the steps below must be justified by that comparison.
  1. `[owner]` Create a fine-grained PAT (contents: read/write, pull-requests: read/write) and add it as the `RELEASE_PLEASE_TOKEN` secret. The workflow's own header documents this exact remedy; it moves Release Please onto the PAT's quota instead of the installation's.
  2. `[owner]` **Disable CodeQL default setup** (Settings → Code security), then add an explicit `.github/workflows/codeql.yml` limited to `python` and `javascript-typescript`. GitHub refuses advanced-configuration uploads while default setup owns a language, so this step is gated on that owner action — a repository-settings change, which §0.3 forbids the agent and §13 authorises the owner. Drop the `actions` language: six workflow files are its entire surface, and it triples per-push API consumption. If the owner declines the settings change, skip this step and rely on (1) and (3) plus the residual-issue path (4).
  3. Stagger startup: move `Documentation` from `push` to `workflow_run` on `Tests` completion, so a merge no longer fires Tests (~10 jobs), Documentation and CodeQL simultaneously against one installation.
  4. If the telemetry step still fails after (2)–(3), keep the analysis result and make the job honest: document the residual GitHub-side limitation in `docs/roadmaps/p2-master-plan.md` "Engineering hygiene" and open a tracking issue, rather than leaving a red check that means "GitHub quota".
- **Done when:** three consecutive `master` pushes show `Release Please` ✅ and `CodeQL` ✅, and `grep` for `rate limit exceeded for installation` across those runs returns nothing. If (4) is reached instead, the acceptance is: CodeQL ✅, and one linked issue records the residual error with evidence.
- **Verify:** `gh run list --branch master --limit 12`, `gh run view <id>`; then `gh run view <id> --log | grep -c "rate limit exceeded"`.
- **Skills/tools:** `ci-cd-and-automation` [active], `github-workflow` [active], `security-and-hardening` [active], `gh` CLI.

#### W1-R2 · Resolve the release-mechanism contradiction (0.5 d)

- **Evidence:** `scripts/next_release.py:3-4` states "Release Please is the authority for the actual release PR (see RELEASING.md)", while `RELEASING.md` describes a seven-step manual checklist as the primary path. Two documents, two owners, one version number.
- **Do:** Make Release Please authoritative everywhere. Rewrite the head of `RELEASING.md`: automation is the normal path; the manual checklist becomes a documented fallback with its trigger conditions (automation broken, emergency patch, no token available). Keep the versioning policy and the five-file bump list — both remain true for the fallback.
- **Done when:** the two documents agree, and `RELEASING.md` names `scripts/next_release.py` as the offline preview.
- **Verify:** read both; `grep -n "fallback" RELEASING.md`.
- **Skills/tools:** `git-workflow-and-versioning` [active], `technical-writing` [active], `architecture-decision-records` [active] (record the decision in the doc, not a new ADR).

#### W1-R3 · Reconstruct the `0.3.0` changelog (1.5 d)

- **Evidence:** 204 commits / 23 merges since `v0.2.1`; one `[Unreleased]` bullet.
- **Do:** Build the changelog from the merge history, not from the existing bullet:
  1. `git log --merges v0.2.1..HEAD` → 23 merge commits; map each to Added / Changed / Fixed / Removed / Security using `release-please-config.json`'s section map.
  2. Fold the ~181 commits that are not behind a merge (204 total minus the 23 merges) into those sections or into an explicit "Internal" line — no silent omissions.
  3. Carry forward the two known limitations the ledger already records: the `httpx2` TestClient deprecation and the SHAP/Matplotlib colormap warnings. Do not claim they are fixed.
  4. Add the verification block (the exact commands run for the release).
  5. Preserve the `0.2.1` section verbatim.
- **Done when:** every one of the 23 merge commits is represented by a changelog line or an explicit internal note; a reviewer can trace each feature line to a PR number.
- **Verify:** `git log --merges --format=%s v0.2.1..HEAD` cross-checked line by line against the diff; `python scripts/check_commit_messages.py --range v0.2.1..HEAD` still passes.
- **Skills/tools:** `git-workflow-and-versioning` [active], `technical-writing` [active], `verification-before-completion` [active].

#### W1-R4 · Cut `v0.3.0` (0.5 d, release approval is `[owner]`)

- **Evidence:** `scripts/next_release.py --range v0.2.1..HEAD` → **MINOR → 0.3.0** (23 `feat`, 50 `fix`). This is the repository's own policy, offline and token-free.
- **Do:** Open the release PR at D5 (after R1–R3) so the sprint's own fixes are included; merge and tag at D10 after §11's exit criteria. Follow `RELEASING.md` (post-`W1-R2`) or let Release Please open it if `W1-R1` landed: bump `pyproject.toml`, `CITATION.cff`, `codemeta.json`, `src/med_research/__init__.py`, `docs/generated/public-status.yaml`; run the metadata check; tag `v0.3.0`; create the GitHub Release from the changelog section. Run a
  `freebuff-auditor` review of the release PR before tagging and record its
  findings in the sprint log.
- **Done when:** tag exists on `master`, the GitHub Release is published, `python scripts/check_public_metadata.py` passes, and the release page body is the `0.3.0` changelog section.
- **Verify:** `git tag --list v0.3.0`, `gh release view v0.3.0`, `python scripts/check_public_metadata.py`.
- **Skills/tools:** `python-pypi-package-builder` [library → **promote**], `deploy-checklist` [library → **promote**], `git-workflow-and-versioning` [active].
- **Note:** this releases the package metadata only. Publishing to PyPI is issue #60 and is out of scope (§14).

#### W1-R5 · Clear the Node 20 action deprecation (0.25 d)

- **Evidence:** Release Please run annotation: `googleapis/release-please-action@v4` targets Node.js 20 and is being forced onto Node.js 24.
- **Do:** Bump the action to the current major and pin the version; re-run once.
- **Done when:** the annotation is gone from a `master` run.
- **Verify:** `gh run view --log` on the next Release Please run.

---

### W2 · Dependency backlog (P0, 4.5 d)

Goal: **all 10 dependabot PRs resolved**, with lockfile parity intact — the
sprint-level target of 13 → ≤2 open PRs is in Appendix B.

#### W2-D1 · Land the green single-dependency PRs (1.0 d)

- **Evidence:** 8 of 10 dependabot PRs are green (`SUCCESS` 8, `SKIPPED` 2, `NEUTRAL` 1 each): #135 oauthlib, #133 dev-deps group, #131 filelock, #128 multidict, #126 aiohttp, #125 meeko, #123 matplotlib, #122 sentence-transformers.
- **Do:** Merge oldest first. After each merge, confirm the dual lock set is coherent — this repo pins through `requirements*.txt` **and** `uv.lock`, so a dependabot PR can leave them disagreeing.
- **Done when:** 8 merged and `python scripts/lock_verify.py` prints a successful matched count matching the lock.
- **Verify:** `make lock-check`, `python scripts/lock_verify.py`, `make test-offline`.
- **Risk note:** batch-merging without a lock check is how a Dependabot week becomes a broken `master`. One merge, one check.

#### W2-D2 · Resolve `orjson` 3.11.9 → 3.13.0 (#124) (1.0 d)

- **Evidence:** #124 is the one dependabot PR with `FAILURE` checks (2) among otherwise-green siblings.
- **Do:** Identify which checks fail and why (lock drift vs. a real `orjson` behavioural change), fix the cause, and land or close with a recorded reason.
- **Done when:** either merged green, or closed with a comment naming the failing check and the follow-up issue.
- **Verify:** `gh pr checks 124`; if merged, `make test-offline`.

#### W2-D3 · Decide `chromadb` 0.6.3 → 1.5.9 (#127) (1.5 d)

- **Evidence:** +30/−42 across lock files; a major-version jump two majors ahead, touching `semantic_search`.
- **Do:** Attempt the migration behind the existing semantic-search tests. If the API surface has moved beyond a safe same-sprint change, **close the PR**, pin an explicit upper bound in `requirements.in`, and open a migration issue with the concrete failing call sites. Do not merge a two-major jump on green CI alone.
- **Done when:** either merged with semantic-search tests passing, or closed + bounded + issue filed.
- **Verify:** `pytest tests/ -k semantic_search -n 0`; `make lock-check`.

#### W2-D4 · Retire the stale-PR trackers (#111, #112) (0.5 d)

- **Evidence:** #111 and #112 exist to reconcile PRs #49 and #53, both superseded by later dependency work.
- **Do:** Close #49/#53 if still open, comment with the superseding commit/PR, then close #111 and #112 with a link to that comment.
- **Done when:** zero open issues labelled `dependencies` that describe superseded PRs.

#### W2-D5 · Stop the PR sprawl at the source (0.5 d)

- **Evidence:** `.github/dependabot.yml` groups only dev dependencies, with `open-pull-requests-limit: 5` for pip.
- **Do:** Add a `runtime-patch` group (patch + minor for non-dev packages) and keep one grouped `dev-dependencies` PR, so a normal week produces ≤2 PRs. Keep the existing `rdkit` major ignore and the `redis<6.5` guard — both encode real constraints (Kombu) and must not be dropped in a rewrite.
- **Done when:** the next Monday cycle produces ≤2 pip PRs; the ignore rules are still present.
- **Verify:** compare next week's PR count; `python -c "import yaml..."` or `check-yaml` pre-commit hook.

**Skills/tools:** `git-workflow-and-versioning` [active], `python-pypi-package-builder` [library], `python-testing-patterns` [active], `pre-commit` (`lock-check` hook), `gh` CLI.
**Gap:** no installed skill covers Dependabot policy. Record the rule in `AGENTS.md` instead of installing a skill (§8, gap 1).

---

### W3 · Beta gate 1 — public demo live (P1, 2.25 d; owner-gated at E3)

The runbook is complete and the CI already validates both Compose files. This
workstream **executes it**; it does not redesign hosting. A service search for
free container hosting returned no better fit than the documented path
(Heroku Eco with the Student Developer Pack credit, Azure Container Apps as
documented fallback), so introducing a new provider would add cost and risk for
no gain.

#### W3-E1 · Prove the demo locally (0.5 d)

- **Do:** `docker build -f Dockerfile.demo -t nosograph-demo .`, then
  `docker compose -f docker-compose.demo.yml up --build`.
- **Done when:** `/api/health` returns liveness; `/api/ready` returns
  `demo.demo_mode: true` plus the snapshot version; `POST /api/jobs` returns
  `403 demo_read_only`; `CORS_ORIGINS` is not `*`; `DASHBOARD_CSP_MODE=enforce`.
- **Verify:** the four requests above, transcript pasted into the sprint log.
- **Skills/tools:** `docker-patterns` [active], `fastapi-patterns` [active], `security-and-hardening` [active].

#### W3-E2 · Build and pin the snapshot (0.5 d)

- **Do:** Run `scripts/build_demo_snapshot.py`; record SHA-256, byte size, disease count and generator commit in the manifest. Commit the manifest, not the database.
- **Done when:** the manifest exists in-repo and the same builder reproduces the same checksum twice.
- **Verify:** two consecutive builds → identical checksum.

#### W3-E3 · Owner deployment block (0.25 d, `[owner]`)

- **Do:** Create the Heroku app, set the eight config vars from
  `docs/deployment-demo.md`, add `HEROKU_API_KEY` and `HEROKU_APP_NAME` as
  repository secrets, then run **Public demo deploy (manual)**.
- **Done when:** the workflow's own smoke checks (health, ready, Compare
  preview) pass inside Actions.
- **Blocker if skipped:** E4/E5 cannot proceed. Nothing in E1/E2 depends on it, which is why they come first.

#### W3-E4 · Verify the hosted demo independently of its deploy job (0.75 d)

- **Do:** Do not accept the deploy job's own smoke check as proof.
  1. `curl` `/api/health`, `/api/ready` (assert the snapshot version), and a
     Compare preview POST from outside the runner.
  2. Attempt a blocked mutation and confirm `403 demo_read_only`.
  3. Drive the three flagship surfaces in a browser and capture one
     screenshot each: Atlas (tier filters), Evidence Explorer (claim →
     provenance), Compare (2–5 conditions → export).
  4. Check response `Content-Type`s and the browser console for errors.
- **Done when:** all four pass against the public origin, and the URL + date +
  snapshot version are recorded in `docs/deployment-demo.md` (replacing the
  "no public URL is live" status line).
- **Verify:** `curl -sS <origin>/api/ready`; browser console via the preview
  tools; screenshots in the sprint log.
- **Skills/tools:** `canary-watch` [library → **promote**], `browser-qa` [library],
  `playwright-best-practices` [active], `observability-and-instrumentation` [active], `accessibility-engineering` [active].
- **Note:** the deploy workflow's internal smoke check is a build-time
  assertion, not production verification. Treating it as the latter is exactly
  the "CI green means live" mistake this repository's `AGENTS.md` warns about.

#### W3-E5 · Cost, kill switch and status honesty (0.25 d)

- **Do:** Record dyno count, the monthly cost basis (Eco dyno vs Student credit —
  re-check at deploy time), the shutdown command (`heroku ps:scale web=0`), and
  the rollback (re-push the previous image tag).
- **Done when:** `docs/deployment-demo.md` has a dated "Cost boundary" and
  "Shutdown" line that matches the running configuration.

---

### W4 · Beta gate 4 — Playwright ≥90% (P1, 3.25 d)

#### W4-F1 · Make the denominator honest, then measure (0.5 d) — **never cut**

- **Evidence:** the beta criterion is "Playwright slow suite ≥90% pass" and no
  pass rate is recorded. Worse, three different denominators are in play today:
  - `-m "browser and not network"` collects **43** tests today; after step 0 it
    collects **54** (the 11 workspace tests rejoin the set), which is why step 2
    re-reads the denominator rather than trusting this paragraph;
  - `tests/test_evidence_workspace_browser.py` declares only
    `pytestmark = [pytest.mark.slow]` (no `browser`), so its tests are silently
    deselected — and those are exactly the `structure-modal` /
    WebSocket-fallback paths `W4-F2` must fix;
  - `make test-browser` hardcodes three filenames, missing
    `tests/test_demo_browser.py` and `tests/test_docs_home_browser.py`.
  A ≥90% figure on the 43-test subset would exclude the module under repair.
- **Do, in order:**
  0. Add `pytest.mark.browser` to `tests/test_evidence_workspace_browser.py`
     (`pytestmark = [pytest.mark.slow, pytest.mark.browser]`). `AGENTS.md`
     documents it as a deterministic, fixture-backed browser module, so the
     marker is a correction, not a reclassification.
  1. Point `make test-browser` at `-m "browser and not network"` instead of the
     three hardcoded filenames, so no browser module can be silently missed
     again.
  2. Run that one command three times and record pass/fail/skip per module,
     plus the denominator from `--collect-only` on the same day.
- **Done when:** the gate is **one** command with **one** stated denominator, and
  a dated per-module table exists in the sprint log.
- **Verify:** `.venv/Scripts/python.exe -m pytest tests/ -m "browser and not network" --collect-only -q`
  for the denominator; then the same `-m` expression without `--collect-only`,
  with `-n 0`, three times.
- **Skills/tools:** `playwright-best-practices` [active], `python-testing-patterns` [active], `systematic-debugging` [active], `e2e-testing` [library].

#### W4-F2 · Fix the top flakes by impact (2.0 d)

- **Do, in measured order** (the plan names the candidates from the P2 plan, but
  F1's table decides the order — do not fix a flake that is not in the top
  three):
  1. `_FixtureBackend` coverage for `/api/v1/biomed/structures/*`, corpus
     status, and biomed import status — missing mock routes surface as
     unrelated UI timeouts.
  2. The `structure-modal` intercept race.
  3. WebSocket → polling fallback timeouts under CI load.
- **Done when:** each fixed flake has a deterministic assertion, not a retry or
  a sleep, and its module's pass rate rises in the next F1-style run.
- **Verify:** run the affected module 3× serially; no `pytest-rerunfailures`
  usage added.

#### W4-F3 · Split live from deterministic, using the marker that exists (0.5 d)

- **Evidence:** `pyproject.toml` defines `slow`, `browser`, `unit`,
  `integration`, `network`. The P2 plan proposes a `live` marker; `network`
  already means exactly that.
- **Do:** Classify live-network tests under the existing `network` marker and
  exclude them from the browser gate. Do **not** add a redundant `live` marker.
- **Done when:** the gate command excludes `network` by construction, and CI
  runs the browser gate separately from the weekly live run.

#### W4-F4 · Prove the gate (0.25 d)

- **Done when:** three consecutive browser runs are ≥90% pass, and the number
  is written next to the beta criterion in `ROADMAP.md`.
- **Verify:** three recorded runs of the identical `G4` command, same denominator.

---

### W5 · Debt (stretch — cut at D5 unless core is on track)

| ID | Task | Issue | Effort | Done when |
|---|---|---|---|---|
| W5-G1 | One UTC utility: aware-now, machine ISO, `YYYYMMDDTHHMMSSZ` filename tokens; runtime stops calling module-level `datetime` constructors | #58 | 1.0 d | Regression tests pin explicit offset + filename shape; `rg "now\(UTC\)\|now\(timezone\.utc\)" src/` shows no direct construction |
| W5-G2 | `httpx2` TestClient migration behind a tested upgrade | #56 | 1.5 d | Locks regenerated, offline + integration green, zero TestClient deprecation warnings, no warning filters |
| W5-G3 | SHAP/Matplotlib colormap deprecation | #57 | 1.0 d | Warnings gone from the ML tier without suppression |

**Skills/tools:** `python-patterns` [active], `error-handling` [active],
`fastapi-patterns` [active], `shap` [active], `matplotlib` [active],
`test-driven-development` [active].

---

### W6 · Community and docs tail (P2, 1.0 d)

| ID | Task | Done when |
|---|---|---|
| W6-1 | Review and merge PR #41 (`/api/health` curl example, +15/−1, green since 2026-08-26) | Merged; issue #31 closed |
| W6-2 | Write the Windows PowerShell quickstart (#66) and **verify it on this Windows host** | Every command in the doc copy-pasted into a clean PowerShell and observed working |
| W6-3 | Triage the 7 `good first issue` entries (#34, #32, #31, #30, #29, #28, #27): each gets repro, acceptance, and a verification command | 7 issues either fixed or rewritten so a contributor can start without asking a question |

W6-2 is cheap here specifically because the development host is Windows with
Git Bash and PowerShell available; it is expensive for anyone else, which is
why it has sat open since September.

---

## 6. Day-by-day

| Day | Lead track | Parallel track (disjoint files) | Owner |
|---|---|---|---|
| D1 Mon 12-07 | W0 baseline lock; W1-R1 diagnosis + CodeQL workflow draft | W1-R2 docs review | Create PAT → `RELEASE_PLEASE_TOKEN` |
| D2 Tue 12-08 | W1-R1 (stagger + CodeQL matrix) | W2-D1 merges 1–4 | Approve #144, #41 |
| D3 Wed 12-09 | W1-R3 changelog reconstruction (bulk) | W2-D1 merges 5–8 | — |
| D4 Thu 12-10 | W1-R3 finish; W1-R5 action bump | W2-D2 orjson | — |
| D5 Fri 12-11 | **Release PR opened**; **W5 cut decision**; W3-E1 local demo | W2-D3 chromadb decision; W3-E2 snapshot pin | — |
| D6 Mon 12-14 | W4-F1 baseline (3 runs) | W3-E3 follow-through | Heroku app + 8 vars + 2 secrets; run deploy |
| D7 Tue 12-15 | W4-F2 flake 1–2 | W3-E4 hosted verification | — |
| D8 Wed 12-16 | W4-F2 flake 3; W4-F3 marker split | W3-E5 cost/kill-switch docs | — |
| D9 Thu 12-17 | W4-F4 gate proof | W6-1, W6-2, W2-D4, W2-D5 | — |
| D10 Fri 12-18 | G5/G6; **`v0.3.0` tag + release approval**; sprint review | W6-3 issue triage | Approve release; walk the demo script |

**Serialization point.** D2–D5 dependency work and the D5 release PR both touch
`pyproject.toml` and the lock files, so they run in sequence, never in
parallel: dependencies first, version bump on top. Any dependency change merged
after D5 forces a release-PR rebase — allowed once, not as a habit.

**D5 checkpoint (hard gate):** if `W1-R1` has not reached at least step (4)
and W1-R3 is under 50% complete, cut W5 entirely, move W6 to the next sprint,
and reduce W4-F2 to the single worst flake. Record the cut in the sprint log —
a cut recorded on the day is a plan; a cut remembered later is an excuse.

---

## 7. Parallel tracks and file ownership

Two tracks run concurrently only when their file sets are disjoint. This
repository's agent convention requires explicit ownership, so:

| Track | Owns | Must not touch |
|---|---|---|
| Lead (W0, W1, W3-E1, W4) | `.github/workflows/**`, `Makefile`, `RELEASING.md`, `CHANGELOG.md`, `CITATION.cff`, `codemeta.json`, `src/med_research/__init__.py`, `docs/generated/public-status.yaml`, `docs/roadmaps/**`, `docs/audits/sprint-2026-12-log.md`, `tests/test_*browser*.py` | lock files, `pyproject.toml`, other `tests/**`, `web/**`, `src/med_research/web/**` |
| W2 — dependency work | `requirements*.in`, `requirements*.txt`, `requirements-*-lock.txt`, `uv.lock`, `pyproject.toml`, `.github/dependabot.yml` | workflows other than `dependabot.yml`, `tests/**`, docs |
| W3-E2/E4/E5 — demo verification | `scripts/build_demo_snapshot.py`, `docs/deployment-demo.md` | everything else |
| W6 — docs tail | `docs/using/**`, `docs/getting-started/**` | everything else |

Every file that any task in §5 writes appears in exactly one row above. The last
three rows share one parallel slot (§4) and run in sequence rather than
concurrently, so a single subagent can hold all three; a second subagent may take
one row only if its file set stays inside that row.

`pyproject.toml` is the one true serialization point: W2 changes dependency pins
before D5, `W1-R4` changes the version after D5. Never both in flight at once.
The sprint log is the lead's file, not the docs track's — every track reports to
the lead, who writes it.

**Merge order inside a workstream:** contracts and docs before behaviour;
behaviour before gates. Never two PRs touching `pyproject.toml` or the lock
files at once — dependency work is strictly serial (§W2-D1).

---

## 8. Skills and tooling plan

This repository ships a two-tier skill system (`.agents/skills` +
`.claude/skills` auto-loaded, `skills-library/` on demand). This sprint is the
first body of work that exercises both tiers deliberately.

### 8.1 Active skills used, by workstream

| Workstream | Skills (`[active]` = auto-loaded) |
|---|---|
| W1 | `ci-cd-and-automation`, `github-workflow`, `git-workflow-and-versioning`, `security-and-hardening`, `technical-writing`, `architecture-decision-records` |
| W2 | `git-workflow-and-versioning`, `python-testing-patterns`, `python-pypi-package-builder` *(library — promote, §8.2)* |
| W3 | `docker-patterns`, `fastapi-patterns`, `security-and-hardening`, `observability-and-instrumentation`, `accessibility-engineering`, `playwright-best-practices`, `canary-watch` *(library — promote)*, `browser-qa` *(library)* |
| W4 | `playwright-best-practices`, `systematic-debugging`, `python-testing-patterns`, `code-simplification` |
| W5 | `python-patterns`, `test-driven-development`, `error-handling`, `shap`, `matplotlib` |
| W6 | `technical-writing`, `mkdocs`, `accessibility-engineering` |
| Cross-cutting | `verification-before-completion`, `code-review-and-quality`, `planning-and-task-breakdown` |

### 8.2 Skills to promote into `skills-allowlist.txt` (3 lines, one sync)

| Skill | Why it earns a permanent slot |
|---|---|
| `python-pypi-package-builder` | Covers `pyproject.toml`, `py.typed`, semver, mypy, pre-commit, PyPI publishing — exactly R4 and the postponed #60 |
| `deploy-checklist` | Pre-deployment verification for a release with CI gates; the checklist this sprint needs twice |
| `canary-watch` | Post-deploy URL verification (HTTP, console errors, assets) — E4's independent check |

Promotion is one line each plus `python scripts/sync_skills.py`; demotion is the
reverse. Cost is negligible against ~113k tokens for the full catalogue. Do
this on D1 so all three are auto-loaded for the sprint, and re-run the sync.

### 8.3 Tools, and what each is for

| Tool | Used for |
|---|---|
| `gh` CLI | Run/PR/issue state, `gh run view --log`, release creation |
| `pytest` (+ `-n 0`, `-n auto`) | Tiered verification; serial for browser/golden tests |
| Playwright (`make test-browser`) | Beta-gate measurement and hosted-surface checks |
| Docker + Compose (`--profile demo`) | Local demo proof, snapshot container |
| `mkdocs build` | Docs gate (`docs/roadmaps/` is excluded from the site by design) |
| `ruff`, `mypy` (`typecheck` target) | File-list ratchet, unchanged this sprint |
| 41 scripts in `scripts/` | Specifically: `next_release.py`, `lock_verify.py`, `check_licenses.py`, `check_public_metadata.py`, `check_imports.py`, `check_commit_messages.py`, `build_demo_snapshot.py`, `sync_skills.py` |
| `pre-commit` | `ruff`, `lock-check`, `check-yaml`, private-key detection before push |
| Freebuff subagents | One parallel track with a disjoint file set (§7) |
| `freebuff-auditor` | Review of the release PR before tagging — required by `W1-R4` |
| Browser preview tools | E4's independent verification of the live origin |
| `gravity_index` | Checked for demo hosting; returned no better fit than the documented runbook, so **no new provider** |

### 8.4 Deliberately not used

- **No new SaaS, no paid tier, no trial with a card.** Hosting stays on the
  documented Heroku/Azure path; the spend decision is the owner's (§13).
- **No dependency-upgrade automation** (auto-merge bots): dependency merges
  need a lock-file check each time (§W2-D1).
- **No global tool installs.** Everything needed is already in `.venv` or the
  repo's scripts.
- **No external project tracker.** Issue #96 plus the sprint log are canonical;
  mirroring the sprint into Linear or Notion creates a second source of truth
  that drifts within a week. If the owner wants a board, sync *from* the log,
  never into it.

### 8.5 Skill gaps found while planning (record, do not fill)

1. **No Dependabot/dependency-policy skill.** The rule ("one merge, one lock
   check; group runtime separately from dev") belongs in `AGENTS.md`.
2. **No GitHub rate-limit/quota runbook.** Add a short section to
   `docs/roadmaps/p2-master-plan.md` under Engineering hygiene once `W1-R1`'s
   outcome is known.

Filling gaps by writing a rule down is cheaper than installing another skill;
`skills-library/` already has 1,494 entries and additions need a reason.

---

## 9. Verification gates

Never report a gate as passed without its exit status.

| Gate | When | Command | Pass condition |
|---|---|---|---|
| **G0** | D1 | `ci-local` sequence (§0.2) | exit 0 |
| **G0b** | D1 | `typecheck` file list (§0.2) | exit 0 |
| **G1** | D2–D5 | `python scripts/check_commit_messages.py --range v0.2.1..HEAD` | exit 0 |
| **G2** | after each dep merge | `make lock-check && python scripts/lock_verify.py && make test-offline` | all exit 0 |
| **G3** | D5 | `docker build -f Dockerfile.demo -t nosograph-demo .` + compose up + 4 probes | health/ready 200, `POST /api/jobs` 403 |
| **G4** | D6–D10 | `.venv/Scripts/python.exe -m pytest tests/ -m "browser and not network" -n 0 -q --tb=short` ×3 | ≥90% pass each run, with the denominator stated alongside the number |
| **G5** | D10 | `lint`, `test-offline`, `typecheck` (§0.2 rows) and `python scripts/check_public_metadata.py` | all exit 0 |
| **G6** | D10 | `gh run list --branch master --limit 6` | `Tests` ✅, Release Please ✅, CodeQL ✅ |

**Reporting rule:** a skipped or unavailable gate is reported as skipped, never
as passed. If Playwright browsers are not installed on the host, `G4` is
"not run" until `python -m playwright install chromium` completes.

---

## 10. Risk register

| # | Risk | Likelihood | Impact | Mitigation | Trigger to escalate |
|---|---|---|---|---|---|
| RK1 | Rate limit persists after the PAT + matrix changes | Medium | High (O1 fails) | Option (4): honest job + tracking issue; do not hide it | Two attempts fail at D2 |
| RK2 | Owner cannot create the PAT in time | Medium | High (release PR blocked; the `W1-R2` fallback is needed) | `RELEASING.md` fallback allows a manual 0.3.0 | D2 end |
| RK3 | Heroku credit ineligible / dyno cost not approved | Medium | Medium (O3 partial) | Azure Container Apps fallback is already documented | D6 |
| RK4 | `chromadb` major migration expands | High | Medium | Time-box 1.5 d, else close + pin + issue | D7 midday |
| RK5 | Changelog misses merges | Medium | High (O2 credibility) | Merge-by-merge trace, reviewer checklist, `check_commit_messages` | D3 |
| RK6 | Windows dev host diverges from Linux CI (paths, CRLF, `.env` BOM) | Medium | Medium | the `ci-local` sequence before every push; CI is the arbiter | any local-green/CI-red |
| RK7 | Two tracks collide on lock files | Medium | High | Strict serial dependency work; ownership table (§7) | any conflict |
| RK8 | Playwright flakes are environmental, not test-logic | Medium | Medium | F1 measures per module first; report the number even if <90% | D6 |

RK6 is not hypothetical: `.env.example` already ships a UTF-8 BOM that breaks
`sourcing` on first use, and `/tmp` resolves differently for Windows Python than
for Git Bash. Both cost time when discovered mid-task.

---

## 11. Exit criteria and D10 review script

The sprint is **complete** only when all of the following are observed:

1. `v0.3.0` tag + GitHub Release published, changelog accounting for 23 merges.
2. Three consecutive `master` pushes with `Tests` ✅, Release Please ✅, CodeQL ✅ (or the documented residual-issue variant from `W1-R1` step 4).
3. Open PRs ≤2 — #136 stays a draft until it is split — and no dependabot PR left untouched since the sprint start.
4. Public demo reachable; `/api/ready` reports demo mode + snapshot version; a write attempt returns `403 demo_read_only`.
5. Playwright browser tier measured three times at ≥90%, recorded in `ROADMAP.md`.
6. Issue #96 updated with the sprint outcome; follow-ups filed, not remembered.

**If the owner declines the hosting spend**, O3 is reported PARTIAL: E1 and E2
still prove the demo locally and pin the snapshot, the demo stays parked with
its runbook ready, and no beta claim is made about a live URL.

**D10 review (15 minutes, owner-led):**

```
1. Open the live URL → Atlas tier filters → Evidence Explorer claim →
   provenance chain → Compare 3 conditions → export JSON.
2. curl /api/ready          → demo_mode true, snapshot version matches manifest
3. attempt a mutation       → 403 demo_read_only
4. open the v0.3.0 release  → changelog sections read correctly
5. read the Playwright table → ≥90%, three runs, dated
```

If step 1 or 2 fails, the sprint is **partial**, and the demo is reported as
not live — not as "deployed, pending".

---

## 12. Decisions needed (each has a recommendation)

| # | Decision | Recommendation | Why |
|---|---|---|---|
| 1 | Release authority: Release Please or the manual checklist? | **Release Please authoritative; manual = documented fallback** | `next_release.py` and `release-please-config.json` already implement that policy; the docs are the outlier |
| 2 | Cut `0.3.0` this sprint, or wait? | **Cut at D10** | 23 `feat` commits are unreleased; `next_release.py` confirms MINOR; the longer it waits the larger the changelog debt |
| 3 | Demo hosting: Heroku Eco vs Azure fallback | **Heroku Eco, with scale-to-zero kill switch** | Already documented and CI-validated; no new provider, no new integration |
| 4 | `chromadb` major: land or pin? | **Attempt to D7; else pin + issue** | Two majors of API movement is not a same-sprint merge on green CI alone |
| 5 | PR #136 (29,814-line draft docs bundle) | **Split into ≤5 PRs; keep as draft until then** | A 30k-line PR cannot be reviewed, so it will not merge, so the work stays invisible |
| 6 | Dependabot auto-merge | **No auto-merge; yes to grouping** | Lock files need a human/agent check per merge |

If no answer arrives by D1, proceed with the recommendation and record the
assumption in the sprint log. None of these is irreversible.

---

## 13. Owner actions (the only blocking items that are not code)

| # | Action | Time | Blocks |
|---|---|---|---|
| 1 | Create fine-grained PAT (contents + pull-requests: write) → secret `RELEASE_PLEASE_TOKEN` | 10 min | W1-R1, therefore O1 |
| 2 | Approve merges of #144 and #41 | 2 min | PR count |
| 3 | Heroku app + 8 config vars + secrets `HEROKU_API_KEY`, `HEROKU_APP_NAME`; approve Eco dyno cost or confirm Student credit | 20 min | W3-E3/E4, therefore O3 |
| 4 | Approve `v0.3.0` tag + GitHub Release at D10 | 1 min | O2 |
| 5 | Confirm the six decisions in §12 (or accept the recommendations) | 5 min | sequencing |
| 6 | If `W1-R1` step 4 is reached: decide whether CodeQL's residual failure may stay non-blocking | 5 min | O1's acceptance variant |
| 7 | If `W1-R1` step 2 is taken: disable CodeQL **default setup** in Settings → Code security, so an explicit workflow can upload | 2 min | W1-R1 |

---

## 14. Out of scope — and why

| Item | Issues | Why not this sprint |
|---|---|---|
| Contradiction engine, knowledge-gap engine | #87, #88 | Need Explorer depth + Evidence Quality feedback from real users |
| Workbench, temporal trajectories, model registry | #93, #94, #95 | P3 roadmap; no beta dependency |
| FHIR, OMOP, Phenopacket, SDK, MCP | #81, #82, #80, #83, #84 | Interop after contracts stabilize; SDK needs a frozen `/api/v1` |
| Source-sync expansion (HPOA, MONDO, CT.gov, GWAS, ClinVar, Reactome, GEO) | #70–#75, #78 | **Beta gate item 5 needs a second hosted dry-run proof** — first candidate next sprint, not now |
| Package rename, PyPI publishing | #85, #60 | v0.4.0 decisions; renaming before a stable release doubles migration cost |
| L3 curation, Vina targets beyond SLE | #77, #79 | Research work with domain-expert review, not an engineering sprint |
| Biomarker contract, trials depth, repurposing loop | #90, #89, #91 | Depend on source sync above |

---

## 15. Appendix A — disposition of all 43 open issues

| Issue | Title (short) | Disposition |
|---|---|---|
| #112 | Reconcile stale Ruff/mypy PR | **W2-D4** close |
| #111 | Refresh stale orjson PR | **W2-D4** close |
| #96 | Roadmap follow-up tracker | **Sprint tracker** — update at D10 |
| #68 | Deploy snapshot-backed public demo | **W3** |
| #66 | Windows PowerShell quickstart | **W6-2** |
| #63 | Playwright ≥90% gate | **W4** |
| #60 | Trusted PyPI publishing | Parked → v0.4.0 (skill: `python-pypi-package-builder`) |
| #58 | UTC timestamp standard | **W5-G1** (stretch) |
| #57 | SHAP/Matplotlib warnings | **W5-G3** (stretch) |
| #56 | `httpx2` TestClient migration | **W5-G2** (stretch) |
| #34 | SLE vs Alzheimer comparison example | **W6-3** contributor triage |
| #32 | Fixture-backed evidence record | **W6-3** |
| #31 | curl example for `/api/health` | **W6-1** (PR #41) |
| #30 | Missing license URL in source registry | **W6-3** |
| #29 | Promote scaffold toward L2 | **W6-3** |
| #28 | Alt text / caption review | **W6-3** |
| #27 | Expand one FAQ answer | **W6-3** |
| #71 | MONDO release lifecycle | Parked — **next sprint candidate #1** (beta gate 5) |
| #70 | HPOA lifecycle | Parked — next sprint candidate #2 (beta gate 5) |
| #72 | ClinicalTrials.gov lifecycle | Parked — after #70/#71 |
| #73 | ClinVar refresh | Parked — same sync framework |
| #74 | Reactome/GO refresh | Parked — same sync framework |
| #75 | GWAS Catalog pipeline | Parked — same sync framework |
| #76 | PubMed corpus foundation | Parked — P2 Wave 4 |
| #78 | Governed live GEO download | Parked — P2 Wave 4 |
| #79 | Vina targets beyond SLE | Parked — research/curation |
| #77 | Promote reference disease to L3 | Parked — research/curation |
| #80 | Phenopacket export | Parked — P2 Wave 3 |
| #81 | FHIR Evidence/Condition export | Parked — post-beta |
| #82 | OMOP concept mapping | Parked — post-beta |
| #83 | Python SDK from OpenAPI | Parked — needs frozen `/api/v1` |
| #84 | MCP server | Parked — after SDK |
| #85 | `med-research` → `nosograph` rename | Parked — v0.4.0 decision |
| #86 | Causal mechanism-edge semantics | Parked — architecture, post-beta |
| #87 | Contradiction engine | Parked — P2 Wave 5 |
| #88 | Knowledge-gap engine | Parked — P2 Wave 5 |
| #89 | Trials depth | Parked — needs #72 |
| #90 | Biomarker contract | Parked — no diagnostic model yet |
| #91 | Repurposing OT evidence loop | Parked — hypothesis labeling first |
| #92 | Hypothesis contract | Parked — P2 design |
| #93 | Workbench multi-object investigations | Parked — P3 |
| #94 | Temporal trajectories | Parked — P3 |
| #95 | Computational model registry | Parked — P3 |

Every open issue appears exactly once. Issue #31 is closed by PR #41, which is
tracked in Appendix B.

**Nothing is left unclassified.** 16 issues are in the sprint or its stretch
list; 27 are parked, each with a named reason and — for the two sync issues —
a named next-sprint slot. 16 + 27 = 43.

---

## 16. Appendix B — disposition of all 13 open PRs

| PR | Title | State | Action |
|---|---|---|---|
| #144 | `fix(skills)`: term wider than the snippet window | MERGEABLE; Tests ✅, Documentation ✅, 3 ✗ are the CodeQL analyses | **Merge D2** |
| #136 | docs: NosoVolution program + launch handoff | Draft, +29,814/−0 | **Split (§12.5)**; do not merge as-is |
| #135 | oauthlib 4.0.0 → 4.0.1 | green | **W2-D1** |
| #133 | dev-dependencies group (5 updates) | green | **W2-D1** |
| #131 | filelock 3.32.2 → 4.2.1 | green | **W2-D1** |
| #128 | multidict 6.7.1 → 6.9.1 | green | **W2-D1** |
| #127 | chromadb 0.6.3 → 1.5.9 | green checks, major migration | **W2-D3** |
| #126 | aiohttp 3.14.3 → 3.14.4 | green | **W2-D1** |
| #125 | meeko 0.7.1 → 0.8.0 | green | **W2-D1** |
| #124 | orjson 3.11.9 → 3.13.0 | 2 ✗ | **W2-D2** |
| #123 | matplotlib 3.11.1 → 3.11.2 | green | **W2-D1** |
| #122 | sentence-transformers 6.0.1 → 6.2.0 | green | **W2-D1** |
| #41 | docs: curl example for `/api/health` | green since 2026-08-26 | **W6-1** merge |

Target by D10: **13 → ≤2 open PRs** (expected: only #136, still a draft until it
is split; every dependabot PR is merged or closed with a reason).

---

## 17. Sprint log convention

Create `docs/audits/sprint-2026-12-log.md` on D1 and append — never rewrite —
one entry per working day:

```
## D<N> — <date>
Done:        <task ids completed, with PR numbers>
Verified:    <gate id → command → exit status / number>
Discovered:  <new facts that change the plan>
Cut/added:   <scope changes, and the reason>
Next:        <the single most important thing tomorrow>
```

The log is the evidence trail for §11, and it is what makes the sprint
reviewable after the fact. A plan without a log becomes a wish list within two
weeks.

---

## References

- [P2 master plan](p2-master-plan.md)
- [Roadmap](../../ROADMAP.md)
- [Technical debt ledger](../../TECHNICAL_DEBT_ISSUES.md)
- [Release process](../../RELEASING.md)
- [Demo deployment runbook](../deployment-demo.md)
- [Public roadmap (visitor-facing)](../project/roadmap.md)
