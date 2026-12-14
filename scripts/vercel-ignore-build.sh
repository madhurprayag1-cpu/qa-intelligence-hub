#!/bin/sh
# Vercel "Ignored Build Step" (vercel.json ignoreCommand).
#
# Exit 0 = SKIP the build. Exit 1 = BUILD. Every unclear case builds.
#
# - Production always builds.
# - A Preview build is skipped only when no deployable path changed between
#   the branch's merge base with main and HEAD, i.e. across ALL commits of the
#   branch, not only the last one (the old `git diff HEAD^ HEAD` skipped a
#   push whose last commit was docs-only even if an earlier commit changed
#   backend code).
# - If the merge base cannot be found (no remote, shallow history, network
#   error), the last successfully deployed commit of this branch
#   (VERCEL_GIT_PREVIOUS_SHA) is the base instead. If that is not available
#   either, or git fails in any way, the build runs.
#
# Overridable for tests: QAH_IGNORE_REMOTE (remote to fetch main from) and
# QAH_IGNORE_MAIN (main branch name).

DEPLOYABLE_PATHS="api backend frontend domains qa-engine ai-engine requirements requirements.txt vercel.json .qa tests/catalog .python-version .nvmrc scripts/vercel-ignore-build.sh"
MAIN_BRANCH="${QAH_IGNORE_MAIN:-main}"
FETCH_DEPTH=200

if [ "$VERCEL_ENV" = "production" ]; then
  echo "ignore-build: production, building."
  exit 1
fi

remote="${QAH_IGNORE_REMOTE:-}"
if [ -z "$remote" ]; then
  if git remote get-url origin >/dev/null 2>&1; then
    remote=origin
  elif [ "$VERCEL_GIT_PROVIDER" = "github" ] && [ -n "$VERCEL_GIT_REPO_OWNER" ] && [ -n "$VERCEL_GIT_REPO_SLUG" ]; then
    remote="https://github.com/$VERCEL_GIT_REPO_OWNER/$VERCEL_GIT_REPO_SLUG.git"
  fi
fi

base=""
if [ -n "$remote" ] && git fetch --quiet --no-tags --depth="$FETCH_DEPTH" "$remote" \
    "+refs/heads/$MAIN_BRANCH:refs/qah-ignore/main" >/dev/null 2>&1; then
  # Vercel clones shallowly; deepen HEAD's history so the merge base is reachable.
  if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = "true" ]; then
    git fetch --quiet --no-tags --deepen="$FETCH_DEPTH" "$remote" >/dev/null 2>&1 || true
  fi
  base=$(git merge-base HEAD refs/qah-ignore/main 2>/dev/null) || base=""
fi

if [ -z "$base" ] && [ -n "$VERCEL_GIT_PREVIOUS_SHA" ] \
    && git cat-file -e "$VERCEL_GIT_PREVIOUS_SHA^{commit}" 2>/dev/null; then
  base="$VERCEL_GIT_PREVIOUS_SHA"
fi

if [ -z "$base" ]; then
  echo "ignore-build: no comparison base found, building."
  exit 1
fi

# shellcheck disable=SC2086 # DEPLOYABLE_PATHS is a word list on purpose.
if git diff --quiet "$base" HEAD -- $DEPLOYABLE_PATHS; then
  echo "ignore-build: no deployable path changed since $base, skipping."
  exit 0
fi
echo "ignore-build: deployable paths changed since $base (or git failed), building."
exit 1
