# CI supply-chain controls

What runs, where, and whether it blocks a merge.

| Control | Where | Blocks? |
|---|---|---|
| Every `uses:` pinned to a 40-char commit SHA with a `# vX.Y.Z` comment | `qa-engine/action_pins.py`, run by `supply-chain.yml` (`workflow-lint`) and by `tests/unit/test_action_pins.py` in the backend job | Yes (backend job is a required check) |
| Workflow lint (expressions, contexts, job graph, action inputs) | `actionlint` 1.7.12, checksum-verified, in `workflow-lint` | Only if made a required check |
| SBOM (SPDX JSON) per Docker image | `anchore/sbom-action` in `sbom-and-scan`; artifact `sbom-<image>.spdx.json` | No |
| Image vulnerability scan | `anchore/scan-action` (Grype) on the SBOM; counts in the job summary, report artifact `grype-<image>` | No (informational) |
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
- Turn the image scan into a gate (e.g. `fail-build: true`, `severity-cutoff: critical`, `only-fixed: true`) once the current baseline is reviewed.
- Enable actionlint's shellcheck integration after fixing existing `run:` script warnings.
- Make `workflow-lint` a required check in the branch ruleset (owner action).
