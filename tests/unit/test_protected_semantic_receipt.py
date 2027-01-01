"""Synthetic controls: no protected producer or release authority exists."""

from copy import deepcopy
import hashlib
import json

import pytest

from protected_semantic_receipt import check_receipt


def inputs():
    anchor = {
        "repository": "example/trusted-controller",
        "repository_id": 901,
        "workflow": ".github/workflows/observe.yml",
        "workflow_id": 902,
        "job_name": "independent-proof",
        "ref": "refs/heads/main",
        "revision": "a" * 40,
        "key_sha256": "b" * 64,
        "role": "independent-semantic-observer",
        "required_jobs": [
            "backend",
            "checkpoint",
            "frontend",
            "e2e",
            "E2E (firefox)",
            "E2E (webkit)",
            "E2E (mobile-chrome)",
            "E2E (mobile-safari)",
        ],
    }
    expected = {
        "candidate_repository": "example/candidate",
        "candidate_sha": "c" * 40,
        "candidate_parent": "d" * 40,
        "registry": {
            "revision": "d" * 40,
            "raw_sha256": "e" * 64,
            "canonical_sha256": "f" * 64,
            "source_sha256": "1" * 64,
        },
        "producer": {
            "repository_id": 901,
            "workflow_id": 902,
            "workflow": ".github/workflows/observe.yml",
            "ref": "refs/heads/main",
            "revision": "a" * 40,
            "run_id": 903,
            "attempt": 1,
            "job_id": 904,
            "job_name": "independent-proof",
            "status": "PASS",
        },
        "artifact": {
            "id": 905,
            "size_in_bytes": 4096,
            "sha256": "2" * 64,
            "repository_id": 901,
            "run_id": 903,
            "head_sha": "a" * 40,
            "expired": False,
        },
        "producer_upload": {
            "repository_id": 901,
            "run_id": 903,
            "attempt": 1,
            "job_id": 904,
            "artifact_id": 905,
            "artifact_size_in_bytes": 4096,
            "artifact_sha256": "2" * 64,
        },
        "jobs": [
            {"name": "backend", "run_id": 10, "attempt": 2, "job_id": 3, "status": "PASS"},
            {"name": "checkpoint", "run_id": 10, "attempt": 2, "job_id": 4, "status": "PASS"},
        ],
        "cases": [
            {
                "runner": "pytest",
                "run_id": 10,
                "attempt": 2,
                "job_id": 3,
                "stable_test_id": "case-1",
                "source_sha256": "3" * 64,
                "report_sha256": "4" * 64,
                "events_sha256": "5" * 64,
                "contract_sha256": "6" * 64,
                "comparison_sha256": "7" * 64,
                "status": "PASS",
            },
        ],
    }
    for job_id, (runner, job_name) in enumerate(
        (
            ("vitest", "frontend"),
            ("chromium", "e2e"),
            ("firefox", "E2E (firefox)"),
            ("webkit", "E2E (webkit)"),
            ("mobile-chrome", "E2E (mobile-chrome)"),
            ("mobile-safari", "E2E (mobile-safari)"),
        ),
        20,
    ):
        expected["jobs"].append({"name": job_name, "run_id": 11, "attempt": 1, "job_id": job_id, "status": "PASS"})
        expected["cases"].append(
            {
                **expected["cases"][0],
                "runner": runner,
                "stable_test_id": runner + "-case",
                "run_id": 11,
                "attempt": 1,
                "job_id": job_id,
            }
        )
    controller = {k: v for k, v in anchor.items() if k != "required_jobs"}
    anchor["candidate_repository"] = expected["candidate_repository"]
    anchor["registry"] = deepcopy(expected["registry"])
    anchor["case_inventory_sha256"] = inventory_digest(expected["cases"])
    receipt = {
        "schema_version": 1,
        "controller": controller,
        "evidence": deepcopy(expected),
        "issued_at": 1000,
        "expires_at": 1200,
    }
    return anchor, expected, receipt


def inventory_digest(cases):
    return hashlib.sha256(
        canonical(sorted((c["runner"], c["stable_test_id"], c["source_sha256"], c["contract_sha256"]) for c in cases))
    ).hexdigest()


def canonical(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


_UNSET = object()


def check(
    anchor,
    expected,
    receipt,
    verifier=None,
    *,
    raw=None,
    now=1100,
    signature=b"fake-test-signature",
    trusted_upload=_UNSET,
):
    if trusted_upload is _UNSET:
        # A distinct fixture stands in for externally obtained upload metadata.
        trusted_upload = inputs()[1]["producer_upload"]
    return check_receipt(
        anchor=anchor,
        expected=expected,
        receipt_raw=canonical(receipt) if raw is None else raw,
        signature=signature,
        now=now,
        verify_signature=verifier,
        trusted_upload=trusted_upload,
    )


def test_synthetic_signature_interface_never_grants_release_authority():
    anchor, expected, receipt = inputs()
    seen = []

    def synthetic(key, raw, signature):
        seen.append((key, raw, signature))
        return True

    result = check(anchor, expected, receipt, synthetic)
    assert result.conformant
    assert not result.producer_attested and not result.release_authorized
    assert seen == [(anchor["key_sha256"], canonical(receipt), b"fake-test-signature")]


@pytest.mark.parametrize("verifier", [None, lambda *_: False, lambda *_: 1])
def test_missing_or_non_boolean_signature_refused(verifier):
    anchor, expected, receipt = inputs()
    assert not check(anchor, expected, receipt, verifier).conformant


@pytest.mark.parametrize("now", [999, 1200, True])
def test_stale_future_or_noninteger_time_refused(now):
    anchor, expected, receipt = inputs()
    assert not check(anchor, expected, receipt, lambda *_: True, now=now).conformant


@pytest.mark.parametrize("field", ["repository", "workflow", "ref", "revision", "key_sha256", "role"])
def test_controller_pin_cannot_be_replaced(field):
    anchor, expected, receipt = inputs()
    receipt["controller"][field] = "attacker"
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("field", ["candidate_sha", "candidate_parent", "artifact"])
def test_receipt_cannot_replace_exact_observed_evidence(field):
    anchor, expected, receipt = inputs()
    receipt["evidence"][field] = "9" * 64
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("kind", ["missing", "extra", "duplicate", "fail", "unknown-runner"])
def test_case_inventory_is_exact_and_independently_validated(kind):
    anchor, expected, receipt = inputs()
    cases = expected["cases"] if kind in {"duplicate", "fail", "unknown-runner"} else receipt["evidence"]["cases"]
    if kind == "missing":
        cases.clear()
    elif kind == "extra":
        cases.append({**cases[0], "stable_test_id": "extra"})
    elif kind == "duplicate":
        cases.append(deepcopy(cases[0]))
    elif kind == "fail":
        cases[0]["status"] = "FAIL"
    else:
        cases[0]["runner"] = "unknown"
    if kind in {"duplicate", "fail", "unknown-runner"}:
        receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_prior_parent_source_pin_and_required_job_attempt_cannot_be_replaced():
    anchor, expected, receipt = inputs()
    for change in ("registry", "job", "attempt", "numeric_type"):
        altered = deepcopy(expected)
        if change == "registry":
            altered["registry"]["revision"] = "8" * 40
        elif change == "job":
            altered["jobs"].pop()
        elif change == "attempt":
            altered["jobs"][0]["attempt"] = 3
        else:
            altered["jobs"][0]["attempt"] = True
        # Even a synthetically accepted, otherwise matching signature is not enough.
        assert not check(anchor, altered, {**receipt, "evidence": altered}, lambda *_: True).conformant


def test_duplicate_fields_noncanonical_bytes_and_unknown_fields_refused():
    anchor, expected, receipt = inputs()
    raw = canonical(receipt)
    duplicate = raw.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1')
    for value in (duplicate, raw + b" ", b"not-json", canonical({**receipt, "unexpected": True})):
        assert not check(anchor, expected, receipt, lambda *_: True, raw=value).conformant


def test_verifier_exception_is_denial():
    anchor, expected, receipt = inputs()

    def unavailable(*_):
        raise RuntimeError("synthetic outage")

    assert not check(anchor, expected, receipt, unavailable).conformant


@pytest.mark.parametrize("change", ["raw_registry_digest", "source_registry_digest", "case_source", "case_identity"])
def test_matching_receipt_and_observations_cannot_replace_owner_pinned_inventory(change):
    anchor, expected, receipt = inputs()
    if change == "raw_registry_digest":
        expected["registry"]["raw_sha256"] = "0" * 64
    elif change == "source_registry_digest":
        expected["registry"]["source_sha256"] = "0" * 64
    elif change == "case_source":
        expected["cases"][0]["source_sha256"] = "0" * 64
    else:
        expected["cases"][0]["stable_test_id"] = "different"
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("field,value", [("run_id", 90), ("attempt", 99), ("job_id", 4), ("job_id", True)])
def test_each_case_is_bound_to_exact_expected_runner_job(field, value):
    anchor, expected, receipt = inputs()
    expected["cases"][0][field] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize(
    "field,value",
    [
        ("repository_id", 900),
        ("workflow_id", True),
        ("run_id", 0),
        ("attempt", False),
        ("job_id", -1),
        ("job_name", "wrong"),
        ("status", "FAIL"),
    ],
)
def test_invalid_producer_native_identity_denied_even_with_matching_receipt(field, value):
    anchor, expected, receipt = inputs()
    expected["producer"][field] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("field,value", [("id", True), ("size_in_bytes", 200_000_001), ("sha256", "bad")])
def test_invalid_detached_artifact_native_identity_denied(field, value):
    anchor, expected, receipt = inputs()
    expected["artifact"][field] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_receipt_only_producer_and_artifact_id_substitutions_denied():
    anchor, expected, receipt = inputs()
    for target, field in (
        ("producer", "run_id"),
        ("producer", "attempt"),
        ("producer", "job_id"),
        ("artifact", "id"),
        ("artifact", "size_in_bytes"),
    ):
        wrong = deepcopy(receipt)
        wrong["evidence"][target][field] += 1
        assert not check(anchor, expected, wrong, lambda *_: True).conformant


def test_same_exact_runner_job_cannot_claim_multiple_report_or_event_digests():
    anchor, expected, receipt = inputs()
    for digest in ("report_sha256", "events_sha256"):
        wrong = deepcopy(expected)
        wrong["cases"].append({**wrong["cases"][0], "stable_test_id": "extra-case", digest: "8" * 64})
        repinned = deepcopy(anchor)
        repinned["case_inventory_sha256"] = inventory_digest(wrong["cases"])
        assert not check(repinned, wrong, {**receipt, "evidence": wrong}, lambda *_: True).conformant


def test_all_required_runner_families_required_even_if_incomplete_inventory_pinned():
    anchor, expected, receipt = inputs()
    expected["cases"].pop()
    anchor["case_inventory_sha256"] = inventory_digest(expected["cases"])
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("field", ["contract_sha256", "comparison_sha256"])
def test_per_case_contract_and_comparison_digest_required(field):
    anchor, expected, receipt = inputs()
    del expected["cases"][0][field]
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize(
    "field,value", [("revision", "9" * 40), ("ref", "refs/heads/other"), ("workflow", ".github/workflows/other.yml")]
)
def test_observed_producer_run_source_must_match_control_pin(field, value):
    anchor, expected, receipt = inputs()
    expected["producer"][field] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize(
    "field,value", [("repository_id", 902), ("run_id", 123), ("head_sha", "9" * 40), ("expired", True)]
)
def test_detached_artifact_must_belong_to_exact_observed_producer_run(field, value):
    anchor, expected, receipt = inputs()
    expected["artifact"][field] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_multiple_cases_in_same_runner_are_allowed_with_exact_consistent_native_digests():
    anchor, expected, receipt = inputs()
    expected["cases"].append({**expected["cases"][0], "stable_test_id": "case-2"})
    anchor["case_inventory_sha256"] = inventory_digest(expected["cases"])
    receipt["evidence"] = deepcopy(expected)
    result = check(anchor, expected, receipt, lambda *_: True)
    assert result.conformant and not result.producer_attested and not result.release_authorized


def test_contract_digest_is_pinned_and_comparison_digest_is_bound_to_observation():
    anchor, expected, receipt = inputs()
    expected["cases"][0]["contract_sha256"] = "9" * 64
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant
    anchor, expected, receipt = inputs()
    receipt["evidence"]["cases"][0]["comparison_sha256"] = "9" * 64
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_same_archive_replayed_as_different_producer_attempt_is_denied():
    anchor, expected, receipt = inputs()
    expected["producer"]["attempt"] += 1
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_missing_independent_upload_association_fails_closed():
    anchor, expected, receipt = inputs()
    assert not check(anchor, expected, receipt, lambda *_: True, trusted_upload=None).conformant


@pytest.mark.parametrize("field", ["attempt", "job_id", "artifact_id", "artifact_size_in_bytes", "artifact_sha256"])
def test_matching_receipt_and_expected_cannot_replace_separate_upload_association(field):
    anchor, expected, receipt = inputs()
    upload = expected["producer_upload"]
    upload[field] = "9" * 64 if field == "artifact_sha256" else upload[field] + 1
    receipt["evidence"] = deepcopy(expected)
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


def test_explicit_different_producer_attempt_requires_independently_observed_new_upload():
    anchor, expected, receipt = inputs()
    expected["producer"]["attempt"] += 1
    expected["producer_upload"]["attempt"] += 1
    receipt["evidence"] = deepcopy(expected)
    # Even the candidate's matching expected and receipt cannot replace the
    # independent source of the upload association.
    assert not check(anchor, expected, receipt, lambda *_: True).conformant


@pytest.mark.parametrize("value", [True, 0, -1, "1"])
def test_upload_attempt_must_be_strict_positive_native_integer(value):
    anchor, expected, receipt = inputs()
    expected["producer_upload"]["attempt"] = value
    receipt["evidence"] = deepcopy(expected)
    assert not check(
        anchor, expected, receipt, lambda *_: True, trusted_upload=deepcopy(expected["producer_upload"])
    ).conformant
