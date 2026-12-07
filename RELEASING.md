# Releasing NosoGraph

This document describes how to cut a new NosoGraph release. The Python package still publishes as `med-research` during the compatibility period.

## Release authority

**Release Please is the authority for the release PR.** The `Release Please` workflow
([`.github/workflows/release-please.yml`](.github/workflows/release-please.yml)) runs on
every push to `master`, reads Conventional Commits against
[`release-please-config.json`](release-please-config.json) and
[`.release-please-manifest.json`](.release-please-manifest.json), and maintains the
release pull request: version bump, `CHANGELOG.md` section, tag, and GitHub Release
on merge.

[`scripts/next_release.py`](scripts/next_release.py) is the **offline preview** of the
same policy — it answers "none, patch, minor, or major?" without a token or network
call:

```bash
python scripts/next_release.py --range v0.2.1..HEAD
```

The manual checklist under [Manual release checklist](#manual-release-checklist-fallback)
is the **documented fallback**, not the primary path. Use it only when automation
cannot do the job (trigger conditions are listed there).

## Versioning

NosoGraph follows [Semantic Versioning](https://semver.org/) on a pre-1.0 public-alpha line:

- **Patch** (`0.1.1`): backward-compatible fixes, documentation, and dependency updates
- **Minor** (`0.2.0`): features or intentional breaking CLI, API, package, or data-contract changes, with migration notes
- **Stable** (`1.0.0`): supported CLI, API, package naming, and data contracts have explicit compatibility commitments

The historical v2.1.0–v2.4.0 tags predate this deliberate public-alpha baseline. They remain immutable audit records but do not define the current compatibility line.

The canonical version lives in [pyproject.toml](pyproject.toml) (`project.version`).

## Automated release (normal path)

1. Merge Conventional Commits to `master` through reviewed pull requests.
2. Release Please opens or updates the release PR with the version bump and the
   `CHANGELOG.md` section. Review the version (use `scripts/next_release.py` to
   preview the classification) and the changelog.
3. The repository owner approves and merges the release PR. Release Please then
   creates the tag and the GitHub Release.
   - Without a `RELEASE_PLEASE_TOKEN` secret, the release PR is opened with
     `GITHUB_TOKEN` and its own pushes do not trigger `Tests` or `Documentation`.
     Run the required checks on the release branch manually before merging.

## Manual release checklist (fallback)

Use this only when automation cannot: Release Please is broken or rate-limited,
an emergency patch must ship immediately, or no token is available to open the
release PR. Record the trigger in the release PR description.

1. **Update [CHANGELOG.md](CHANGELOG.md)** with a dated entry under `## [X.Y.Z]` including:
   - Summary of user-visible changes
   - Verification commands run (`make lint`, `make test-offline`, etc.)

2. **Bump version** in `pyproject.toml`, `CITATION.cff`, `codemeta.json`, `src/med_research/__init__.py`, and `docs/generated/public-status.yaml`.
3. **Run `python scripts/check_public_metadata.py`.**

4. **Run verification locally:**

   ```bash
   make lint
   make test-offline
   make lock-check
   python -m med_research.cli disease validate sle --strict
   ```

5. **Commit** the version and changelog updates through a pull request to `master`.

6. **Tag and push:**

   ```bash
   git tag -a vX.Y.Z -m "NosoGraph vX.Y.Z"
   git push origin master --tags
   ```

7. **Create a GitHub Release** from the tag:
   - Title: `vX.Y.Z`
   - Body: copy the CHANGELOG section for that version
   - Attach build artifacts if distributing Docker images

## Docker images (optional)

For container releases, rebuild and tag after the git tag:

```bash
docker build -t med-research:X.Y.Z .
docker tag med-research:X.Y.Z med-research:latest
```

Document any required environment variables in [docs/deployment.md](docs/deployment.md).

## PyPI (not automated)

PyPI publishing is not configured in CI. If distributing via PyPI in the future, add a `publish` workflow triggered on `v*` tags after `make lock-check` and the test suite pass.

## Security releases

For security fixes, follow [SECURITY.md](SECURITY.md): coordinate privately, land the fix on `master` (workflows also listen to `main`), tag a patch release, and publish a GitHub Security Advisory.
