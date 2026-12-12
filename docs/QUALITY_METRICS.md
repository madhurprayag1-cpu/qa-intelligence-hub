# Test Coverage and Mutation Testing

Test pass rate, code coverage, and mutation score measure different things and must not be conflated.

## Coverage reports in CI

The backend CI test step produces:
- JUnit XML: `test-results/pytest-report.xml`
- Coverage XML: `test-results/coverage.xml`
- HTML report: `test-results/coverage-html/`
- Terminal report with missing lines

The existing backend CI evidence artifact uploads these files. Coverage includes `backend/app`, `qa-engine`, and `ai-engine`.

Run locally after installing `backend/requirements.txt`:

```bash
PYTHONPATH=backend:qa-engine:ai-engine python -m pytest \
  --cov=backend/app --cov=qa-engine --cov=ai-engine \
  --cov-report=term-missing \
  --cov-report=xml:test-results/coverage.xml \
  --cov-report=html:test-results/coverage-html
```

No arbitrary coverage threshold is enforced yet. The first complete run should establish a measured baseline before an incremental threshold is selected. Coverage does not replace the full regression or strict quality/security gates.

## Focused mutation analysis

The manually triggered workflow runs Mutmut 3.10.0 against `qa-engine/quality_gate.py` and `qa-engine/regression_selector.py`, using their focused unit tests. It runs on Linux because Mutmut uses process forking.

Run locally on Linux/WSL:

```bash
python -m pip install -r backend/requirements.txt
python -m pip install mutmut==3.10.0
PYTHONPATH=qa-engine:backend:ai-engine mutmut run
mutmut browse
mutmut export-cicd-stats
mutmut badge --output mutation-score.json
```

The workflow uploads Mutmut CI stats and the mutation-score JSON as a 14-day artifact. The first workflow run is a baseline, not a pre-existing score. Review surviving mutants before setting a score threshold; equivalent or unreachable mutants should be documented rather than blindly counted as test gaps.

- **Pass rate** says whether executed tests passed.
- **Coverage** says which lines and branches were exercised.
- **Mutation score** says how many generated code mutations the selected tests detected.

A high pass rate does not prove broad coverage, and coverage alone does not prove assertion effectiveness. Release promotion still requires all mandatory tests to pass with zero failures or skips.
