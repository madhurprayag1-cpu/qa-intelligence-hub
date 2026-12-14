# Branch cleanup

Unneeded branches are deleted automatically by
`.github/workflows/branch-cleanup.yml`, which runs `qa-engine/branch_cleanup.py`.

## When a branch is deleted

All of these must hold. Anything unsure keeps the branch.

| Rule | Why |
|---|---|
| Not the default branch, not protected | Never touch `main` |
| No open PR uses it as head (same repo) | Covers Dependabot and work in review |
| Not matched by a `--keep` pattern | Opt-out for long-lived branches |
| Last commit at least `MIN_AGE_DAYS` old (default 3) | Leaves room for work that was just pushed |
| Merging it into main changes nothing | Its work is already in main |

"Merging changes nothing" is checked with
`git merge-tree --write-tree main <branch>`: the branch is merged when the
resulting tree equals main's tree. This also detects **squash** and rebase
merges, which `ahead_by == 0` misses. A conflict means different work, so the
branch is kept.

## When it runs

| Job | Trigger | Scope |
|---|---|---|
| `after-merge` | a same-repo PR is merged | that PR's head branch, no age limit |
| `sweep` | daily 03:23 UTC, and on demand | every branch, `MIN_AGE_DAYS` = 3 |

The repository setting **Settings > General > Automatically delete head
branches** does the `after-merge` part natively. The job is a backstop and
reports "already gone" when the setting won.

## Run it by hand

Actions > Branch cleanup > Run workflow. Tick `dry_run` to only see the report;
set `min_age_days` to `0` to include fresh branches. Locally:

```bash
GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo \
  python qa-engine/branch_cleanup.py --dry-run --min-age-days 0
```

The job summary lists every branch with its action and reason.

## Recovering a deleted branch

Its commits are in main, so nothing is lost. To restore the name anyway, use
"Restore branch" on its closed PR, or push it again from any clone that has it.
