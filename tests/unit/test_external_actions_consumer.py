"""Owner controller receipt must remain read-only and bind exact source."""

from copy import deepcopy

import pytest

from delivery.external_actions_consumer import verify_external_task
from test_external_consumer_native import NativeFixture, ROOT, RUN, prepare
from test_external_consumer_preflight import BASE, NOW

CONTROLLER_RUN = f"{ROOT}/actions/runs/11"


def setup():
    native = NativeFixture()
    expected = prepare(native).request
    native.responses[CONTROLLER_RUN] = deepcopy(native.responses[RUN])
    native.responses[CONTROLLER_RUN].update(
        {
            "id": 11,
            "path": ".github/workflows/external-task-verify.yml",
            "status": "in_progress",
            "conclusion": None,
        }
    )
    return native, expected


def verify(native, expected, **kwargs):
    return verify_external_task(
        native=native,
        controller_run_id=11,
        source_run_id=10,
        issue_number=123,
        trusted_base=BASE,
        approved_requirement_digest=expected.requirement_digest,
        approved_packet_digest=expected.packet_digest,
        now=NOW,
        **kwargs,
    )


def test_verified_inputs_assemble_non_authorizing_receipt():
    native, expected = setup()
    result = verify(native, expected)
    assert result["source_run_id"] == 10
    assert result["controller_run_id"] == 11
    assert result["artifact_id"] == 30
    assert result["packet_digest"] == expected.packet_digest
    assert result["source_preflight_verified"] is True
    assert result["ready_for_execution"] is False
    assert result["publication_authorized"] is False
    assert result["release_authorized"] is False
    assert native.reads.count(CONTROLLER_RUN) == 2


def test_controller_missing_native_owner_blocks_source_read():
    native, expected = setup()
    native.reads.clear()
    native.responses[CONTROLLER_RUN]["triggering_actor"]["id"] = 999
    with pytest.raises(ValueError):
        verify(native, expected)
    assert RUN not in native.reads


def test_exact_owner_packet_digest_is_mandatory():
    native, expected = setup()
    from dataclasses import replace

    with pytest.raises(ValueError):
        verify(native, replace(expected, packet_digest="b" * 64))


def test_controller_drift_during_source_read_blocks_receipt():
    native, expected = setup()
    original = native.get

    def racing(endpoint, *, max_bytes):
        result = original(endpoint, max_bytes=max_bytes)
        if endpoint == CONTROLLER_RUN and native.reads.count(endpoint) == 2:
            result["run_attempt"] = 2
        return result

    native.get = racing
    with pytest.raises(ValueError):
        verify(native, expected)


def test_native_workflow_exact_read_only_trigger_and_pins():
    from pathlib import Path

    definition = (Path(__file__).resolve().parents[2] / ".github/workflows/external-task-verify.yml").read_text()
    assert "on:\n  workflow_dispatch:\n" in definition
    assert definition.count("permissions:") == 1
    assert "permissions:\n  contents: read\n  issues: read\n  actions: read\n" in definition
    assert "github.event.repository.private == false" in definition
    assert "persist-credentials: false" in definition
    for forbidden in ("secrets.", "contents: write", "id-token:", "pull_request:", "push:", "environment:"):
        assert forbidden not in definition
    for pin in (
        "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
        "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
        "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
    ):
        assert pin in definition


def test_runner_entrypoint_denies_non_actions_execution(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    from delivery.external_actions_consumer import main

    assert main() == 1
    assert "no execution, publication or release authority" in capsys.readouterr().out
