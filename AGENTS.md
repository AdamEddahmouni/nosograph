# AGENTS.md

## Cursor Cloud specific instructions

This is **NosoGraph**, the whole product (research platform + documentation site),
not only the historical `med-research` package name.

- **Public website:** MkDocs on GitHub Pages
  (`https://adameddahmouni.github.io/nosograph/`). Pages is documentation, not the
  FastAPI app.
- **CLI:** `nosograph` (compatibility alias `med-research`). During public-alpha
  the installable package remains `med-research` and the import path remains
  `med_research`.
- **Local app:** source `.env`, then
  `python -m med_research.cli serve --host 127.0.0.1 --port 8000`. The vanilla-JS
  dashboard is at `/` on that local server; it is not hosted on Pages.

Standard commands live in `README.md`, `CONTRIBUTING.md`, and the `Makefile` —
reference those rather than duplicating them. The notes below capture only
non-obvious, environment-specific gotchas.

NosoGraph is research software, not clinical advice. Local freezes, artifacts,
and unpushed branches are not the deployed product — do not call work complete
if it exists only locally or unpushed. GitHub Pages is not the app.

### Environment layout
- Dependencies are installed into a project virtualenv at `.venv` (the startup
  update script refreshes it from the lock files). Activate with
  `source .venv/bin/activate` (Unix/macOS) or `.venv\Scripts\activate` (Windows),
  or invoke `.venv/bin/python` / `.venv/Scripts/python.exe`. There is no
  globally-installed `med_research`.
- Repository-managed Cloud config lives in [`.cursor/environment.json`](.cursor/environment.json):
  Dockerfile base image (Python 3.12 + build tools + Redis), `install` syncs the
  venv from lock files, `start` runs [`scripts/cloud-agent-start.sh`](scripts/cloud-agent-start.sh)
  to start Redis.
- Verify pins with `python scripts/lock_verify.py` (it prints how many locked
  packages matched). Do not hardcode a package count here. If it fails, re-run
  the update script.

### Running the web app (dashboard + API)
- Load env first: `set -a && . ./.env && set +a` (a copy of `.env.example`), then
  `python -m med_research.cli serve --host 127.0.0.1 --port 8000`. The dashboard
  is at `/`.
- Startup **fails** with `API_KEY must be set when DEBUG=false` if `.env` is not
  loaded — the process reads config from environment variables, and `serve` does
  NOT auto-load `.env`. Always source `.env` (which sets `DEBUG=true`) before
  serving or running the Celery worker.
- `.env.example` starts with a UTF-8 BOM, so sourcing it prints a harmless
  `./.env: line 1: #: command not found` warning. Ignore it.
- GitHub Pages ≠ this app. Pages deploys MkDocs docs from `master`/`main`; the
  FastAPI dashboard stays local unless you self-host it.

### Async jobs (Celery + Redis)
- On Cloud Agent builds, Redis is started by `start` / [`scripts/cloud-agent-start.sh`](scripts/cloud-agent-start.sh).
  On a plain VM without that script, start Redis manually and idempotently with
  `redis-server --daemonize yes` (verify with `redis-cli ping` → `PONG`).
  Redis is only needed for async dashboard jobs and the integration test tier;
  pure CLI and the offline unit suite do not require it.
- Start the worker with `.env` sourced:
  `celery -A med_research.web.tasks.analysis_tasks worker --loglevel=info --concurrency=2`.

### Testing
- Use the `Makefile` targets: `make test-offline` (fast unit tier),
  `make test-integration` (needs Redis). Tests run under `pytest-xdist`
  (`-n auto` in `pyproject.toml` addopts); to run a single test serially, pass
  `-n 0` (NOT `-p no:xdist`, which breaks the `-n` addopt).
- Playwright browser tests (`tests/test_evidence_workspace_browser.py`, slow
  tier) need a browser: `python -m playwright install chromium` (one-off; cached
  in `~/.cache/ms-playwright`).
- Browser modules share one session-scoped Playwright session
  (`tests/conftest.py::browser`). Never open a private `sync_playwright()` in a
  browser test module: the sync API keeps its asyncio loop marked as running, so
  a second session in the same xdist worker errors at fixture setup with
  "It looks like you are using Playwright Sync API inside the asyncio loop".
  The slow tier runs every browser module in one `pytest -m slow` invocation.
- Local pre-push gate: `make ci-local` (ruff check/format, lock verify,
  lock-check, license policy audit, import/metadata/font checks, serial offline
  pytest). It does **not** run `make typecheck` or Playwright.

### GitHub Actions
- **Public OSS:** hosted Actions are free on public repositories (standard
  runners). The `Tests` workflow runs on push/PR to `master`/`main`; slow/live
  tests run weekly or via `workflow_dispatch`.
- **Private forks** of a public repo still consume the fork owner's Actions
  quota.
- After PR #102: `make typecheck` is an explicit Makefile file-list ratchet.
  CI has a standalone `typecheck` job that runs `make typecheck` strictly (no
  `continue-on-error` / `|| true`). The Tests aggregator (`required-tests`)
  needs `lint`, `security`, `test`, `integration-tests`, and `typecheck`.
  Typecheck is therefore **merge-blocking** transitively via the required
  `Tests` check (no GitHub ruleset UI change; approvals stay 0). License
  policy audit and SPDX SBOM generation run in the `security` job (which the
  aggregator does require). Current repository version: `0.3.0` (v0.3.0 released 2026-12-07; nothing published to PyPI).
- `disease validate --all --strict` is **not** a merge gate: the 10k scaffold
  registry is expected to exit non-zero. Hosted CI validates the original
  curated eight (`sle` … `ad`) only.

### Agent skills (`.agents/skills`, `.claude/skills`, `skills-library/`)
- ~1.5k Agent Skills are installed (see `skills-lock.json`). Clients list every
  skill found in `.agents/skills/` (Codebuff/Freebuff priority) and
  `.claude/skills/` (Claude Code compatibility) in the request, and the whole
  catalogue is ~113k tokens per request, so it is split in two.
- `skills-allowlist.txt` holds the curated set; `python scripts/sync_skills.py`
  copies exactly those into both auto-loaded directories and moves everything
  else to `skills-library/`, which no client scans. A library skill stays
  installed and readable — promote it by adding one line, demote it by removing
  one.
- `skills-index.md` (tracked) lists all ~1.5k skills by name with a one-line
  description, generated by the same script. Find one with
  `python scripts/sync_skills.py --search <term>` (searches active and library).
- Run `python scripts/sync_skills.py` after any `npx skills add`/`update`/
  `install`: all three re-materialise the **entire** catalogue in the auto-loaded
  directories, which is ~113k tokens per request until the sync runs. They can
  also reset curated skills that were edited by hand, because the locked copy
  wins on the next sync.
- `.agents/skills/`, `.claude/skills/` and `skills-library/` are gitignored
  because they are generated; only the lockfile, the allowlist, the index and
  `scripts/sync_skills.py` are tracked. `npx skills install` then
  `python scripts/sync_skills.py` rebuilds them.
- `medical-imaging-review` is vendored by hand (the CLI rejects its YAML), so it
  is absent from the lockfile and `npx skills install` will not restore it.
