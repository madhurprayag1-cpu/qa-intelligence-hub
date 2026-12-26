# CI supply-chain controls

What runs, where, and whether it blocks a merge.

| Control | Where | Blocks? |
|---|---|---|
| Every `uses:` pinned to a 40-char commit SHA with a `# vX.Y.Z` comment | `qa-engine/action_pins.py`, run by `supply-chain.yml` (`workflow-lint`) and by `tests/unit/test_action_pins.py` in the backend job | Yes (both jobs are required checks) |
| Every `actions/checkout` sets `persist-credentials`: `false`, or `true` with a reason comment in a job that pushes | `qa-engine/action_pins.py`, same two jobs. `tests/unit/test_ci_hygiene.py` also fails when a job that pushes installs packages | Yes |
| Workflow lint (expressions, contexts, job graph, action inputs) | `actionlint` 1.7.12, checksum-verified, in `workflow-lint` | Yes (required check since Dec 17 2026) |
| SBOM (SPDX JSON) per Docker image | `anchore/sbom-action` in `sbom-and-scan`; artifact `sbom-<image>.spdx.json` | No |
| Image vulnerability scan | `anchore/scan-action` (Grype) on the SBOM; every Critical and every fixable High annotated on the run, all counts in the job summary, report artifact `grype-<image>` | Yes for **Critical or High with a fix available** (`sbom-and-scan` gate step). Those without a fix are reported only. Accepted risks: `.grype.yaml` (reason + review date per entry) |
| Keep pins current | Dependabot `github-actions` (SHA + comment) and `docker` (base images), weekly | n/a |
| Existing checks | `pip-audit`, `npm audit --audit-level=high`, Bandit, Gitleaks (pinned + checksum), CodeQL in `ci.yml` / `codeql.yml` | Yes |

## Why SHA pins
A tag such as `@v7` can be moved by whoever controls the action repository; a
compromised tag then runs new code in our CI (2025 `tj-actions/changed-files`
incident). A commit SHA cannot move.

## Known findings without a fix (25 Dec 2026)
The scan of the backend image lists 2 Critical and 64 High findings, and no fixed
version for any of them. The two Criticals are CVE-2026-151128 and
CVE-2026-151129 in `perl-base`. Source: the annotations of
[job 160023682689](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51763417011/job/160023682689).
The gate lets them pass because there is nothing to upgrade to. It fails on the
first run whose scan data lists a fix. The production site on Vercel does not
use this image; `docker/compose.portfolio.yaml` does. The numbers change with
the scan data, so read the newest run.

## Adding or updating an action
1. Resolve the release tag to its commit: `git ls-remote --tags https://github.com/<owner>/<repo> <tag>`
   (for annotated tags use the `^{}` line).
2. Write `uses: owner/repo@<sha> # vX.Y.Z`.
3. For `actions/checkout`, add `persist-credentials: false` under `with:`. Only a
   job that runs `git push` keeps the token: `true # <why>`, and it installs nothing.
4. Run `python qa-engine/action_pins.py .github/workflows`.

## Next steps (not done yet)
- Enable actionlint's shellcheck integration after fixing existing `run:` script warnings.

## Backend image hardening
`docker/backend.Dockerfile` pins `python:3.13-slim` by digest, runs
`apt-get upgrade` so Debian security fixes newer than the base image are
applied, and uninstalls `pip` after installing requirements (build-time only).
`pytest` stays in the image: the remediation API runs regression pytest
subprocesses at runtime.
`docker/frontend.Dockerfile` runs `apk upgrade` in the nginx stage for the
same reason (first gated run found a fixable Critical in zlib).
