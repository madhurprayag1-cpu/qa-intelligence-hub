"""The committed OpenAPI baseline must match the running application.

``.qa/openapi-baseline.json`` is the contract that the CI breaking-change gate
(qa-engine/openapi_diff.py) compares against on the next pull request. If it
is stale, later breaking changes would be measured against an old contract.
"""

import json

from openapi_diff import DEFAULT_BASELINE, compare_specs, dump_spec, export_app_spec, load_spec


def test_committed_openapi_baseline_is_current():
    current = export_app_spec()
    baseline = load_spec(DEFAULT_BASELINE)
    if dump_spec(baseline) != dump_spec(current):
        changes = [f"{f.level}: {f.rule} {f.operation} {f.location}" for f in compare_specs(baseline, current)]
        raise AssertionError(
            "The API contract changed but .qa/openapi-baseline.json was not regenerated. Run\n"
            "  python qa-engine/openapi_diff.py export\n"
            "and commit the result. Detected changes:\n  " + "\n  ".join(changes or ["(formatting only)"])
        )


def test_baseline_is_canonical_json():
    """Sorted, indented JSON keeps review diffs small and deterministic."""
    text = DEFAULT_BASELINE.read_text(encoding="utf-8")
    assert text == dump_spec(json.loads(text))
