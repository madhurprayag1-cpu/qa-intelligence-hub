#!/bin/sh
# Vercel "Ignored Build Step" (vercel.json ignoreCommand).
#
# Exit 0 = SKIP the build. Exit 1 = BUILD.
#
# Only production (main) is built on Vercel. The project is on the free Hobby
# plan, so every build counts; pull requests (dependabot included) are tested
# by GitHub CI, not by a Vercel Preview.
#
# - VERCEL_ENV=production always builds (case and surrounding spaces ignored).
# - VERCEL_ENV=preview is always skipped, whatever paths changed.
# - Anything else (unset, development, a custom environment) builds, so an
#   unexpected value can never skip a production deploy.

env_name=$(printf '%s' "${VERCEL_ENV:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')
ref="${VERCEL_GIT_COMMIT_REF:-unknown}"

case "$env_name" in
  production)
    echo "ignore-build: production build of $ref, building."
    exit 1
    ;;
  preview)
    echo "ignore-build: preview build of $ref skipped; only production (main) builds on Vercel, PRs are tested by GitHub CI."
    exit 0
    ;;
  *)
    echo "ignore-build: VERCEL_ENV='${VERCEL_ENV:-}' is not preview, building to be safe."
    exit 1
    ;;
esac
