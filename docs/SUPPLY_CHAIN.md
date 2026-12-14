# CI supply-chain controls

What runs, where, and whether it blocks a merge.

| Control | Where | Blocks? |
|---|---|---|
| Every `uses:` pinned to a 40-char commit SHA with a `# vX.Y.Z` comment | `qa-engine/action_pins.py`, run by `supply-chain.yml` (`workflow-lint`) and by `tests/unit/test_action_pins.py` in the backend job | Yes (backend job is a required check) |
| Workflow lint (expressions, contexts, job graph, action inputs) | `actionlint` 1.7.12, checksum-verified, in `workflow-lint` | Only if made a required check |
| SBOM (SPDX JSON) per Docker image | `anchore/sbom-action` in `sbom-and-scan`; artifact `sbom-<image>.spdx.json` | No |
| Image vulnerability scan | `anchore/scan-action` (Grype) on the SBOM; every Critical/High annotated on the run, counts in the job summary, report artifact `grype-<image>` | Yes for **Critical with a fix available** (`sbom-and-scan` gate step); unfixed Criticals and Highs are reported only. Accepted risks: `.grype.yaml` (reason + review date per entry) |
| Keep pins current | Dependabot `github-actions` (SHA + comment) and `docker` (base images), weekly | n/a |
| Existing checks | `pip-audit`, `npm audit --audit-level=high`, Bandit, Gitleaks (pinned + checksum), CodeQL in `ci.yml` / `codeql.yml` | Yes |

## Why SHA pins
A tag such as `@v7` can be moved by whoever controls the action repository; a
compromised tag then runs new code in our CI (2025 `tj-actions/changed-files`
incident). A commit SHA cannot move.

## Adding or updating an action
1. Resolve the release tag to its commit: `git ls-remote --tags https://github.com/<owner>/<repo> <tag>`
   (for annotated tags use the `^{}` line).
2. Write `uses: owner/repo@<sha> # vX.Y.Z`.
3. Run `python qa-engine/action_pins.py .github/workflows`.

## Next steps (not done yet)
- Extend the image gate to fixable High once the High baseline is cleared.
- Make `sbom-and-scan` a required check in the branch ruleset (owner action).
- Enable actionlint's shellcheck integration after fixing existing `run:` script warnings.
- Make `workflow-lint` a required check in the branch ruleset (owner action).

## Backend image hardening
`docker/backend.Dockerfile` pins `python:3.13-slim` by digest, runs
`apt-get upgrade` so Debian security fixes newer than the base image are
applied, and uninstalls `pip` after installing requirements (build-time only).
`pytest` stays in the image: the remediation API runs regression pytest
subprocesses at runtime.
`docker/frontend.Dockerfile` runs `apk upgrade` in the nginx stage for the
same reason (first gated run found a fixable Critical in zlib).
