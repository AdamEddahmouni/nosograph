# Sprint log — Release unblock and beta gate (2026-12)

Spec: [sprint-2026-12-plan.md](../roadmaps/sprint-2026-12-plan.md). Format: §17.
Host: Windows + PowerShell/Git Bash; `make` is absent, so every gate below uses
the §0.2 command map. Sprint calendar starts 2026-12-07; entries are dated when
they were actually executed.

## D1 — 2026-12-06

Done: W0-1 baseline locked (snapshot below, PR #146); W0-2 local gate sequence
run; W0-3 typecheck ratchet run; W1-R1 diagnosis (step 0) complete and
Documentation staggered behind Tests (PR #147); W1-R5 release-please action
bumped to v5.0.0 (PR #145); W1-R2 release authority documented (PR #148); §8.2
three skills promoted (`python-pypi-package-builder`, `deploy-checklist`,
`canary-watch`, PR #149; sync: active=56 library=1491 allowlisted=56 strays=0).

Verified:
- G0 `ci-local` sequence → **not fully green**: 10 of 11 steps exit 0; `python
  scripts/lock_verify.py` exits **1** (`drift detected: 2 missing, 0 mismatched
  of 71 pins`: `nvidia-nccl-cu12`, `uvloop`). Both are Linux-only packages of the
  Linux-resolved lock (via xgboost / uvicorn) with no Windows distribution, so
  the Windows venv cannot satisfy them. The lock files themselves are fresh:
  both `piptools compile --dry-run` calls exit 0 and
  `lock_verify.py --compare-locks requirements-dev-lock.txt` exits 0.
- G0 serial offline pytest → exit 0: **2913 passed, 21 skipped, 102 deselected
  in 622.72s** (4 warnings: httpx2 TestClient deprecation, SHAP/Matplotlib
  colormap).
- G0b `typecheck` → exit 0: `Success: no issues found in 303 source files`.
- Other G0 steps → exit 0: ruff check (5s), ruff format --check (2s), license
  audit, import audit (4281 imports / 21369 files, 286s), public metadata,
  registry harvest (discoverable=10404 harvest=10391 exclusions=13), public fonts.
- G1 `check_commit_messages.py --range v0.2.1..HEAD` → not yet run.

Discovered:
- **Merge-count drift.** §3 says 23 merges since `v0.2.1`; measured: **34**
  (`git log --merges`) / **24 first-parent merges** plus 7 direct commits.
  W1-R3 must account for the measured set, not 23.
- Demo component path drift: the plan lists `web/demo_mode.py`; the file is
  `src/med_research/web/demo_mode.py`.
- `lock_verify` cannot be green on this Windows host for the reason above;
  recorded rather than worked around.
- **W1-R1 diagnosis.** CodeQL passing runs (12:39Z, 15:54Z on 2026-12-05 and
  the 21:02Z scheduled run) all have all three language jobs succeeding;
  failing runs have all three failing with `API rate limit exceeded for
  installation`. The simultaneous-start hypothesis is **not supported**: at
  12:39Z and 15:54Z the same three workflows (Tests, Release Please, CodeQL)
  started in the same minute and CodeQL still passed. The evidence supports
  **cumulative installation-quota exhaustion within the hour**: CodeQL passes
  when it is the first heavy consumer after a quiet hour and fails once Tests
  (~9 jobs), PR CodeQL runs and docs have consumed quota. Every sampled
  `pull_request` CodeQL run on 2026-12-05 also failed with the same string, not
  only master pushes. Release Please fails on every push regardless of timing.

Cut/added: none. `W5` not started (stretch, gated on D5).

Next: owner actions #1 (PAT) and #7 (disable CodeQL default setup) so W1-R1 can
land; then W1-R3 changelog reconstruction.

## D2 — 2026-12-07

Done: W1-R3 changelog reconstruction (PR #150); W4-F1 browser denominator +
three measurements (PR #151); W4-F3 browser CI job (PR #152); W4-F4 measured
number in `ROADMAP.md` (PR #153); W3-E2 snapshot pin (PR #154); W3-E1 local demo
proof; W2-D1 dependency merges #122, #123, #125, #126, #128, #133, #135 and
#155 (filelock, which superseded #131); W2-D2 #124 orjson merged; W2-D3 #127
chromadb merged; #144 merged; #41 carried over as #156 (merged).

Verified:
- G2 after every dependency merge: both `piptools compile --dry-run` calls and
  `lock_verify.py --compare-locks` exit 0, and the offline suite exits 0
  (2913/2914 passed, 21 skipped) after each merge.
- G4: `pytest tests/ -m "browser and not network" -n 0` × 3 → **54/54 passed**
  each run (126s / 225s / 139s), denominator 54 from `--collect-only`.
- G3 (local): demo image built; `/api/health` 200; `/api/ready` 200 with
  `demo_mode: true` and `snapshot_version demo-c261bb954d784035` (matches the
  committed manifest); `POST /api/jobs` → 403 `demo_read_only`; `CORS_ORIGINS`
  is an explicit list; `DASHBOARD_CSP_MODE=enforce`.
- W3-E2: two independent snapshot builds → byte-identical manifests
  (SHA-256 `0274414A…`).
- G1 `check_commit_messages.py --range v0.2.1..f3aae3f46` → **exit 1**: one
  pre-existing commit `26ec39d merge: integrate squashed PR #115 master into
  PR #116 demo branch` uses the disallowed type `merge`. Not rewritten (history
  rewrite is forbidden); recorded.

Discovered:
- `uv.lock` is **gitignored** (`.gitignore:18`) and untracked, so the "dual lock
  set" is only local; the tracked locks are the `requirements*.txt` pair.
- The dev lock must be regenerated on Linux: compiling it on Windows silently
  drops Linux-only packages. The corrected #127 lock was compiled inside the
  demo Docker image and all 13 checks went green.
- CodeQL stayed quota-red on several PRs (all three language jobs). Owner
  approved merging with CodeQL red, documented in issue #157 (§13 item 6).
- #41 is a fork PR: after a branch update GitHub scheduled no CI for the new
  head, so it can never satisfy required checks. Re-landed as #156 rather than
  admin-merging; #41 stays open for the owner to close.
- `lock_verify` on Windows still cannot be green: `nvidia-nccl-cu12` and
  `uvloop` have no Windows wheels (venv re-synced with `uv pip install` of the
  changed packages only, because the full lock install aborts on nccl).
- Demo image build context is ~2 GB, so a rebuild takes ~40 min on this host.

Cut/added: no cuts. W5 still not started (stretch, gated on D5).

Next: release PR (W1-R4) at the D5 checkpoint, then W6-2 (Windows quickstart)
and the §11 exit-criteria sweep.

### D2 addendum (same working day)

Done: W5-G1 UTC clock (PR #162); W6-2 Windows PowerShell quickstart (PR #169);
W6-3 issue triage (#31 closed via #156, six issues rewritten with entry points,
steps and verification commands: #27, #28, #29, #30, #32, #34). Exploratory
agent lanes (each feature split into its own PR): Mendelian randomization
engine (#163), Ctrl/Cmd+K command palette (#164), knowledge-gap engine (#165),
Compare CLI workflow (#166), concept glossary (#167), survival analysis engine
(#168), meta-analysis engine (#170), import-graph auditor (#171), Phenopacket
API (#172), shareable dashboard views (#173, stacked on #164).

Verified: W5-G1 offline suite 2924 passed / 21 skipped (exit 0), mypy 304 files
clean, PR gate clean; W6-2 `mkdocs build --strict` exit 0, serve probe 200 on
`/api/health`, worker started against a temporary Redis, focused tests 3 passed;
import-graph auditor against the real repo: 21,169 modules, 1,274 edges, 0
import-time cycles, 4 baselined layering violations.

Discovered: a bare `python` on this host is 3.10 (below the project minimum) and
`py -3.12` does not resolve even though `py --list` shows 3.12 - `uv venv
--python 3.12` is the verified path; the Linux-resolved locks need the
`nvidia-*`/`uvloop`/`triton` filter to install on Windows; `mkdocs build` warns
about one excluded link in `getting-started/demo.md` (pre-existing INFO, not an
error).

Cut/added: no cuts; added the exploratory lanes above (owner-directed ambition
work, outside the sprint's §5 table but each file-disjoint and PR-separated).

Next: owner merges; then the W1-R4 release PR, and W5-G2/G3 as the remaining
stretch items.

### D1 snapshot (§3 re-measured against the live checkout)

| Fact | Plan §3 | Measured 2026-12-06 | Drift |
|---|---|---|---|
| Branch / HEAD | `master` @ `f3aae3f46` | same; dirty: `ROADMAP.md` modified, sprint plan + `.pytest_tmp5/` untracked | none (as predicted) |
| Package version | `0.2.1` | `0.2.1` (`pyproject.toml:7`, manifest) | none |
| Next version | `0.3.0` MINOR, 175 commits parsed | `0.3.0` MINOR, 175 commits parsed | none |
| Commits / merges since `v0.2.1` | 204 / 23 | 204 / **34** (24 first-parent) | **drift** |
| `CHANGELOG.md` `[Unreleased]` bullets | 1 | 1 | none |
| Open issues | 43 | 43 | none |
| Open PRs | 13 (10 dependabot, #41, #136 draft, #144) | 13, same set | none |
| Unit tier | 2934 of 3071 (137 deselected) | 2934 of 3071 (137 deselected) | none |
| Markers | `slow`, `browser`, `unit`, `integration`, `network`; no `live` | same | none |
| Required gate on HEAD | `Tests` ✅ | `Tests` ✅ (47541756567) | none |
| Red workflows on HEAD | CodeQL ❌ intermittent, Release Please ❌ every push | same (47541756649 / 47541756504) | none |
| Same commit, different trigger | scheduled CodeQL ✅ 21:02Z vs push ❌ 16:23Z | same | none |
| CodeQL matrix | python, javascript-typescript, actions — all fail | all three fail together on failing runs | none |
| Failure string | `API rate limit exceeded for installation` | same in both logs | none |
| Demo components | `Dockerfile.demo`, `docker-compose.demo.yml`, `web/demo_mode.py`, `scripts/build_demo_snapshot.py`, CI `compose-validation`, `/api/ready` | all present; demo_mode at `src/med_research/web/demo_mode.py`; compose-validation job at `test.yml:232`; `/api/ready` at `system.py:124` | path drift only |
| Demo deployment state | never served | same ("No public URL is live until a hosted smoke test passes") | none |
| Dependabot policy | weekly Mon; pip 5, actions 3; only dev grouped | same, `rdkit` major ignore and `redis<6.5` guard present | none |
| Release authority conflict | `next_release.py` says Release Please authoritative; `RELEASING.md` manual primary | same before W1-R2 | resolved by W1-R2 |

## D3 - 2026-12-07 (merge train and release preparation)

Done: every open PR of this sprint merged after owner approval ("review/merge"):
the ten dependency PRs plus #133/#135/#155/#161, the W1/W3/W4 docs and CI PRs
(#145-#154, #158, #159), W5-G1 (#162), W6-2 (#169), and all ten exploratory
agent-lane features (#163-#168, #170-#173; #173 stacked on #164). #160 closed as
superseded by #145. W2-D4 completed (#111/#112 closed as superseded). CodeQL
advanced workflow merged (#175) after the owner disabled default setup; a
timeout was added to Release Please (#176).

Verified:
- G2 after every dependency merge: both pip-compile dry-runs and
  `lock_verify --compare-locks` exit 0 each time; the offline suite exits 0
  (3161 passed, 21 skipped after the full batch).
- CodeQL with the explicit python + javascript-typescript workflow: green on
  its PR and on two consecutive master pushes (no rate-limit string).
- Release Please after the owner added RELEASE_PLEASE_TOKEN: the installation
  rate-limit error is gone, but the run hangs 13+ min in the Python strategy's
  repository-wide `version.py` search on this ~21k-file repo (run 47856370633,
  cancelled by the new 15-minute timeout). Recorded in issue #157.
- Release preparation (PR #174): public metadata check exit 0 at version
  0.3.0; goldens regenerated because `software_version` feeds the research-run
  fingerprint; the README snapshot-date assertion now derives the date instead
  of hardcoding it.

Discovered: a release version bump changes Compare V2 golden run ids (the
software version is part of the fingerprint), so goldens must be regenerated
inside the release PR; Release Please cannot finish on this repository size even
with a valid token.

Cut/added: W5-G2/G3 not started (stretch). No cuts.

Next: owner approval for the v0.3.0 tag and GitHub Release (PR #174), then G5/G6
and the D10 review.

## D4 - 2026-12-07 (release, stretch close-out and backlog clear)

Done: v0.3.0 tagged and GitHub Release published (owner-approved; PR #174).
W5-G2 httpx2 TestClient migration plus the declared httpx runtime dependency
(#179). W5-G3 closed as an upstream residual (#57): every shap release after
0.51.0 requires Python >=3.12 while this project supports 3.11, so the colormap
fix cannot land without dropping 3.11 - owner chose to keep 3.11 and document
it. PR #136 split into six themed PRs (#180-#185) and closed. #41 closed as
superseded by #156. Zero open pull requests remain.

Verified (final master, after every merge):
- lint exit 0; `check_public_metadata.py` exit 0 (version 0.3.0, 12 surfaces);
- typecheck exit 0 (304 files);
- offline suite exit 0: **3180 passed, 2 skipped** in 559.47s (3 warnings, all
  the documented upstream SHAP colormap ones);
- G6: Tests green and CodeQL green on consecutive master pushes; Release
  Please residual accepted as non-blocking (issue #157, owner decision).

Discovered: GitHub Actions had a major outage on 2026-12-07 19:29Z
(https://stspg.io/cnznxb68y8n8); several runs queued for 3+ hours in a zombie
state and were re-triggered with an empty commit once the service recovered.
Also: `uv.lock` is gitignored, and dev locks must be regenerated on Linux.

Cut/added: W5-G3 not fixed (upstream, documented). No gates cut.

Next: nothing open. Remaining owner-facing items: the Release Please residual
decision is recorded; #136/#41 are closed. Future work is the next sprint's
scope (source-sync proofs are the next beta gate).
