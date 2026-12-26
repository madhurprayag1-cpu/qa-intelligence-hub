# Contributing

QA Intelligence Hub is a connected Quality Engineering platform. Contributions should improve an existing capability or add a clearly bounded one; avoid isolated demos and unnecessary abstractions.

## Before changing code
- Read [AGENTS.md](AGENTS.md), [Architecture](docs/ARCHITECTURE.md), [AI workflow](docs/AI_WORKFLOW.md), and [Task Completion Checklist](docs/TASK_COMPLETION_CHECKLIST.md).
- Search for existing implementations before adding a new component.
- Use synthetic data only. Never commit employer-confidential material, customer data, production traces, credentials, or tokens.
- Keep AI logic behind the existing provider abstraction. Core tests must remain deterministic and offline-capable.
- Preserve domain-pack isolation, public API contracts, and production safety boundaries.

## Local validation
Install the tools first: [AGENTS.md, Set up and run](AGENTS.md#set-up-and-run). Run from the repository root unless noted.

```bash
PYTHONPATH=backend:qa-engine:ai-engine python -m pytest tests/domains tests/contract -q   # a fast part, no database server

cd frontend
npm ci
npm run lint
npm test        # Vitest unit tests, no backend needed
npm run build
cd ..

npm ci  # installs the root package.json Playwright dependency and test script
npx playwright install --with-deps chromium
npm run test:e2e  # needs a migrated and seeded database

python qa-engine/portfolio_demo.py
python qa-engine/portfolio_demo.py --json
```

The full Pytest suite needs PostgreSQL and a migrated, seeded database, and the browser tests need a seeded one: follow the steps in [AGENTS.md, Test](AGENTS.md#test).

The CI run also validates PostgreSQL migrations and seeds, the payload pattern check, the RAG benchmark, the frontend build, Playwright E2E and the release checkpoint. The DAST scan with OWASP ZAP is a separate workflow ([docs/DAST.md](docs/DAST.md)). A partial local run is not a substitute for required CI evidence.

## Lint, format and type checks
CI's `Lint (Python)` workflow ([`lint-python.yml`](.github/workflows/lint-python.yml)) runs these with pinned versions; run the same locally from the repository root:

```bash
pip install ruff==0.17.7 mypy==1.18.2
pip install -r backend/requirements.txt   # so mypy sees the real library types

ruff check .            # lint rules in ruff.toml (add --fix for safe autofixes)
ruff format --check .   # formatting; run `ruff format .` to apply it
mypy                    # backend/app, settings in mypy.ini
```

A blind `except Exception` (ruff BLE001) must log with context or catch a narrower type; tests are exempt. Intentional re-exports use `__all__` or `import x as x`. Any `# noqa` or `# type: ignore` needs a specific code and a short reason.

## Pre-commit hooks
[`.pre-commit-config.yaml`](.pre-commit-config.yaml) runs the cheap CI checks on your staged files before each commit: trailing whitespace, end-of-file newline, merge-conflict markers, `ruff check` (rules in `ruff.toml`), `ruff format`, Gitleaks secret scan, and the GitHub Actions SHA-pin check (`qa-engine/action_pins.py`, only when a workflow changes).

```bash
pip install pre-commit
pre-commit install           # once per clone
pre-commit run               # staged files, same as on commit
```

Hook versions are pinned to commit SHAs and match CI (ruff in `lint-python.yml`, Gitleaks in `ci.yml`); update them with `pre-commit autoupdate --freeze`. `pre-commit run --all-files` also fixes whitespace in older files; commit those fixes separately. The hooks are a convenience; CI still runs the real gates.

## Pull-request checklist
- State the problem, scope, implementation, trade-offs, and affected interfaces.
- Add/update focused tests and documentation.
- Include exact validation commands and outcomes.
- Identify migration, configuration, security, and compatibility risks.
- Never claim that tests, scans, deployment, or release passed without exact-commit evidence.
- Do not bypass branch protection or promote with failed, skipped, missing, stale, or wrong-revision mandatory evidence.

A task is complete only when its acceptance criteria and applicable checkpoints pass. Mandatory release regression must be 100% passing with zero failed or skipped required tests. All changes go through pull-request review.
