# OpenSSF / supply-chain readiness (assessment)

Not chasing a badge in this sprint.

| Check | State |
|-------|--------|
| Security policy | Present (`SECURITY.md`) |
| Releases | v0.3.0 is the current public alpha (released 2026-12-07; no Zenodo archive record yet). v0.2.1, v0.2.0, and v0.1.0 are earlier 0.x releases; v0.2.0 and v0.1.0 have Zenodo version DOIs. v2.x is retained as legacy prereleases. |
| Workflow permissions | `contents: read` on Tests |
| Dependabot | Configured |
| Pinned Actions | Uses major tags (`@v7`); pin-to-SHA is a future hardening |
| Branch protection | Ruleset requires `Tests` + `Documentation`, **0** approvals, thread resolution, current branch |
| Signed releases | Tagged commits are GPG-signed (RSA key `B5690EEEBB952194`, e.g. v0.1.0 and v0.3.0); tag objects themselves carry no signature block. Verification needs the maintainer's public key, so do not claim "signed tags" without re-checking. |
| Vulnerability reporting | Private reporting enabled |
| Secret protection | Documented as enabled; **not re-verified** via this environment's GitHub API |
| CodeQL | Explicit `.github/workflows/codeql.yml` (python + javascript-typescript) merged in #175; GitHub default setup is disabled while it owns the languages. Green on consecutive `master` pushes. **Not** a ruleset required check — do not claim merge-blocking. |
| Scorecard | Optional later |

Do not enable noisy workflows solely for a badge.
