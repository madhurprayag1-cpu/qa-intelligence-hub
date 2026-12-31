from dataclasses import asdict
import json
import hashlib

import pytest

from delivery.domain_router import lock_routing, suggest_domains
from delivery.intake import parse_issue
from delivery.orchestrator import dry_run, main

REPO = "madhurprayag1-cpu/qa-intelligence-hub"
OWNER = "madhurprayag1-cpu"
SHA = "a" * 40
PROBLEM = "Cancel PNR after ticket issuance and reprice the itinerary"
PATHS = ["frontend/src/components/StartHerePanel.tsx"]


def event(problem=PROBLEM, actor=OWNER):
    return {
        "repository": {"full_name": REPO},
        "sender": {"login": actor},
        "issue": {
            "number": 394,
            "state": "open",
            "user": {"login": OWNER},
            "body": f"### Problem statement\n{problem}\n### Proposed behavior\nShow notice\n### Testable acceptance criteria\n- Notice is shown\n### Risks and dependencies\nNone",
        },
    }


def receipt(domain="airline", problem=PROBLEM):
    suggestion = suggest_domains(problem)
    return json.loads(
        json.dumps(asdict(lock_routing(problem, suggestion.digest, primary_domain=domain, override=True)))
    )


def parse(payload=None, **kwargs):
    return parse_issue(
        payload or event(),
        repository=REPO,
        trusted_owner=OWNER,
        base_sha=SHA,
        approved_paths=kwargs.pop("approved_paths", PATHS),
        **kwargs,
    )


def test_verified_route_is_bound_to_plan_and_requirement_digest():
    legacy = parse()
    routed = parse(routing_receipt=receipt())
    assert routed.digest != legacy.digest
    assert routed.routing_decision.primary_domain == "airline"
    plan = dry_run(routed)
    assert plan["routing"]["status"] == "verified"
    assert plan["routing"]["digest"] == routed.routing_decision.digest
    assert plan["release_authorized"] is False
    assert plan["mutation_performed"] is False
    assert parse(routing_receipt=receipt("fintech")).digest != routed.digest


def test_legacy_unchanged_and_unbound():
    expected = hashlib.sha256(
        json.dumps(
            {
                "repository": REPO,
                "issue_number": 394,
                "base_sha": SHA,
                "approved_paths": PATHS,
                "fields": {
                    "Problem statement": PROBLEM,
                    "Proposed behavior": "Show notice",
                    "Testable acceptance criteria": "- Notice is shown",
                    "Risks and dependencies": "None",
                },
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    assert parse().digest == parse(routing_receipt=None).digest == expected
    assert dry_run(parse())["routing"] == {"status": "unbound"}


@pytest.mark.parametrize(
    "field,value",
    [
        ("digest", "b" * 64),
        ("policy_version", "old"),
        ("primary_domain", "unknown"),
        ("component_ids", ["backend/auth.py"]),
        ("secondary_domains", ["airline"]),
    ],
)
def test_tampering_rejected(field, value):
    forged = receipt()
    forged[field] = value
    with pytest.raises(ValueError):
        parse(routing_receipt=forged)


def test_stale_or_unauthorized_or_scope_change_rejected():
    with pytest.raises(ValueError):
        parse(event("Different requirement"), routing_receipt=receipt())
    with pytest.raises(ValueError):
        parse(event(actor="other"), routing_receipt=receipt())
    with pytest.raises(ValueError):
        parse(routing_receipt=receipt(), approved_paths=["backend/app.py"])
    for bad in ({}, [], "", {"unexpected": "value"}):
        with pytest.raises(ValueError):
            parse(routing_receipt=bad)


def test_cli_receipt(tmp_path, capsys):
    source = tmp_path / "issue.json"
    source.write_text(json.dumps(event()))
    route = tmp_path / "route.json"
    route.write_text(json.dumps(receipt()))
    argv = [
        "--issue-json",
        str(source),
        "--repository",
        REPO,
        "--trusted-owner",
        OWNER,
        "--base-sha",
        SHA,
        "--approved-path",
        PATHS[0],
        "--routing-receipt-json",
        str(route),
    ]
    assert main(argv) == 0
    assert json.loads(capsys.readouterr().out)["routing"]["status"] == "verified"
    route.write_text('{"x":1}')
    assert main(argv) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"
