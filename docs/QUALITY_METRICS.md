# Test Coverage and Mutation Testing

Test pass rate, code coverage, and mutation score measure different things and must not be conflated.

## Coverage reports in CI

The backend CI test step produces:
- JUnit XML: `test-results/pytest-report.xml`
- Coverage XML: `test-results/coverage.xml`
- HTML report: `test-results/coverage-html/`
- Terminal report with missing lines

The existing backend CI evidence artifact uploads these files. Coverage includes `backend/app`, `qa-engine`, and `ai-engine`.

Run locally after installing `backend/requirements-dev.txt` (it has `pytest-cov`), against a migrated and seeded PostgreSQL database as in [CONTRIBUTING.md](../CONTRIBUTING.md):

```bash
PYTHONPATH=backend:qa-engine:ai-engine python -m pytest \
  --cov=backend/app --cov=qa-engine --cov=ai-engine \
  --cov-report=term-missing \
  --cov-report=xml:test-results/coverage.xml \
  --cov-report=html:test-results/coverage-html
```

**Floors.** CI fails when coverage drops below them. Raise a floor as tests are added; never lower it.

| Part | Floor | Set in | Measured on December 25, 2026 |
| :--- | :--- | :--- | :--- |
| Backend (`backend/app`, `qa-engine`, `ai-engine`), lines and branches together | 82% | `.coveragerc`, `fail_under` | 90.08% (lines 91.84%, branches 83.56%) |
| Frontend | statements 74%, branches 66%, functions 62%, lines 75% | `frontend/vite.config.ts` | 75.94%, 68.48%, 65.76%, 77.12% |

The measured values are local runs of the full suites on commit `136fc4b` (backend against PostgreSQL 16). They are a snapshot, not a live figure: the current value is in the `ci-evidence-backend` artifact of each CI run. Coverage does not replace the full regression or the quality and security gates.

## Mutation testing gate

Mutation testing changes the code (for example `>=` to `>`, `and` to `or`, `True` to `False`) and reruns the tests. A mutant the tests do not notice ("survived") is a bug the suite would miss. Coverage cannot show this: a line can be executed without any assertion that depends on it.

**Tool:** Mutmut 3.10.0 (Linux only; it forks worker processes).

**Scope:** the critical decision modules listed in `.qa/mutation-policy.json`: the release gate (`quality_gate.py`, `cli_gate.py`), flaky detection, requirement traceability, regression selection, the mutation gate itself, and the backend auth, ancillary pricing, production-safety and error-handling modules. FastAPI route handlers (`backend/app/routers/*`) are not listed: Mutmut does not mutate decorated functions, so they would report zero mutants. String-literal mutations are disabled because they mostly change log and report wording, which would add noise rather than signal.

**When it runs** (`.github/workflows/mutation-testing.yml`):

| Trigger | Scope | Gate policy |
| :--- | :--- | :--- |
| Pull request touching `qa-engine/`, `backend/app/core/` or the selected tests | Only the critical modules the PR changes. A change to the gate, its policy or a selected test runs every module. | `DEV_PR_FAST` |
| Nightly (02:30 UTC) and manual | Every critical module | `PRODUCTION_STRICT` |

**How the score gates a release:**

1. `qa-engine/mutation_gate.py report` scores each module: `(killed + timeout) / (all mutants - skipped)`, the same formula as `mutmut badge`. A mutant with no covering test counts against the score.
2. Each module has a floor (`min_score`) in `.qa/mutation-policy.json`. A module below its floor, a module with missing or unfinished results, or a module that produced no mutants fails the report. Missing evidence is never a pass.
3. `cli_gate.py --mutation-json <report>` adds the report to the release quality gate: module regressions block every policy, and the overall score must reach the preset `min_mutation_score` (`PRODUCTION_STRICT` 0.70, `STAGING_STANDARD` 0.65, `DEV_PR_FAST` 0.60).

**Baseline (2026-12-14, full scope, 5.5 min on 4 CPUs):** 53.7% overall before this change, 77.3% after adding targeted tests. Per module: `quality_gate.py` 67% to 99.5%, `auth.py` 51% to 98%, `ancillaries.py` 53% to 98%, `cli_gate.py` 46% to 63% (remaining survivors are report wording/layout and argparse help text), `production_safety.py` 87%, `errors.py` 79%, `mutation_gate.py` 79%, `traceability.py` 75%, `regression_selector.py` 69%, `flaky_tests.py` 66%. Module floors were set from these scores minus 2 points.

**Measured again on December 25, 2026** (local full-scope run, commit `136fc4b`): 80.1% overall, 3,213 of 4,013 mutants detected, every module above its floor. Weakest: `flaky_tests.py` 66.6% and `cli_gate.py` 68.2%. The score covers the ten listed modules only, not the whole code base.

**Ratchet:** floors only go up. After tests improve, run `python qa-engine/mutation_gate.py ratchet --report mutation-report.json`; it sets each floor to the measured score minus `ratchet_tolerance` (2 points, for run-to-run timeout noise), rounded down, and never lowers one. The report lists modules whose floor can be raised. Lowering a floor needs a documented reason in the PR and owner approval (it weakens a gate).

**Why a staging step:** Mutmut 3 names a mutant after its file path (`qa-engine/quality_gate.py` becomes `qa-engine.quality_gate`), but the tests import `quality_gate` and `app.core.auth`. The names never match, so Mutmut stops before testing anything. `mutation_gate.py stage` copies the repository into a work directory and moves `qa-engine/` to `src/` and `backend/app/` to `src/app/`, where Mutmut's names equal the import names. The previous manual workflow lacked this step and could not have produced a score.

Run locally on Linux/WSL:

```bash
python -m pip install -r backend/requirements.txt mutmut==3.10.0
python qa-engine/mutation_gate.py stage --work /tmp/mutation-work      # add --changed-files f.txt to scope it
(cd /tmp/mutation-work && mutmut run && mutmut results)                # mutmut show <name> prints one mutant
python qa-engine/mutation_gate.py report --work /tmp/mutation-work --output-json mutation-report.json
python qa-engine/cli_gate.py --policy PRODUCTION_STRICT --total 1 --passed 1 --failed 0 --mutation-json mutation-report.json
```

Equivalent mutants (a change that cannot alter behaviour) cannot be killed. They stay counted as survivors, which is why floors sit below 100% and are set from the measured baseline instead of a universal number.

- **Pass rate** says whether executed tests passed.
- **Coverage** says which lines and branches were exercised.
- **Mutation score** says how many generated code mutations the selected tests detected.

A high pass rate does not prove broad coverage, and coverage alone does not prove assertion effectiveness. Release promotion still requires all mandatory tests to pass with zero failures or skips.
