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


def test_external_task_packet_binds_exact_receipt_paths_and_role_claim():
    from delivery.external_task import external_task_packet, verify_external_task_packet

    paths = [
        "frontend/src/AirlineView.tsx",
        "tests/ui/airline.spec.ts",
        "tests/unit/test_airline_example.py",
    ]
    req = parse(routing_receipt=receipt(), approved_paths=paths, external_scope=True)
    packet = external_task_packet(req, req.digest)
    assert packet["routing_decision"] == receipt()
    assert packet["approved_paths"] == paths
    assert [task["role"] for task in packet["tasks"]] == [
        "e2e-agent",
        "frontend-agent",
        "qa-engine-agent",
    ]
    assert all(task["domains"] == ["airline"] for task in packet["tasks"])
    assert len({task["branch"] for task in packet["tasks"]}) == 3
    assert verify_external_task_packet(req, req.digest, packet)
    assert external_task_packet(req, req.digest) == packet
    assert PROBLEM not in json.dumps(packet)
    assert not packet["provider_invoked"]
    packet["tasks"][0]["approved_paths"] = ["frontend/src/other.ts"]
    assert not verify_external_task_packet(req, req.digest, packet)


def test_external_task_rejects_unbound_or_changed_scope_and_non_low_risk():
    from delivery.external_task import external_task_packet

    routed = parse(routing_receipt=receipt(), approved_paths=["frontend/src/AirlineView.tsx"], external_scope=True)
    with pytest.raises(ValueError):
        external_task_packet(parse(), routed.digest)
    with pytest.raises(ValueError):
        external_task_packet(routed, "b" * 64)
    with pytest.raises(ValueError):
        external_task_packet(
            parse(routing_receipt=receipt(), approved_paths=["frontend/src/other.ts"]),
            routed.digest,
        )
    payload = event()
    payload["issue"]["body"] = payload["issue"]["body"].replace("None", "High risk")
    with pytest.raises(ValueError):
        parse(payload, routing_receipt=receipt(), approved_paths=["frontend/src/AirlineView.tsx"], external_scope=True)


@pytest.mark.parametrize(
    "domain,router",
    [
        ("airline", "flight_search"),
        ("healthcare", "healthcare"),
        ("fintech", "fintech"),
        ("ecommerce", "ecommerce"),
        ("telecom", "telecom"),
    ],
)
def test_selected_external_domain_backend_and_legacy_pilot_separation(domain, router):
    from delivery.external_task import external_task_packet, verify_external_task_packet

    paths = [
        f"backend/app/routers/{router}.py",
        f"domains/{domain}/knowledge.py",
        f"tests/api/test_{domain}_feature.py",
    ]
    route = receipt(domain)
    req = parse(routing_receipt=route, approved_paths=paths, external_scope=True)
    assert req.scope_version == "selected-domain-external-v1"
    packet = external_task_packet(req, req.digest)
    assert packet["tasks"][0]["role"] == "backend-agent"
    assert packet["tasks"][0]["domains"] == [domain]
    assert verify_external_task_packet(req, req.digest, packet)
    with pytest.raises(ValueError):
        parse(routing_receipt=route, approved_paths=paths)


def test_external_path_scope_refuses_sensitive_ambiguous_and_cross_domain():
    for path in [
        "backend/app/routers/payments.py",
        "backend/app/core/auth.py",
        "backend/app/routers/ecommerce.py",
        "domains/airline/models.py",
        "frontend/src/components/Shared.tsx",
        "tests/api/test_booking_payment.py",
    ]:
        with pytest.raises(ValueError):
            parse(routing_receipt=receipt(), approved_paths=[path], external_scope=True)


def test_external_plan_and_task_cli_same_immutable_digest(tmp_path, capsys):
    from delivery.external_task import verify_external_task_packet

    source = tmp_path / "issue.json"
    source.write_text(json.dumps(event()))
    route = tmp_path / "receipt.json"
    route.write_text(json.dumps(receipt()))
    path = "backend/app/routers/flight_search.py"
    args = [
        "--issue-json",
        str(source),
        "--repository",
        REPO,
        "--trusted-owner",
        OWNER,
        "--base-sha",
        SHA,
        "--approved-path",
        path,
        "--routing-receipt-json",
        str(route),
    ]
    assert main(args + ["--external-plan"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["scope_version"] == "selected-domain-external-v1"
    assert main(args + ["--external-task", "--approved-requirement-digest", plan["requirement_digest"]]) == 0
    packet = json.loads(capsys.readouterr().out)["external_task"]
    req = parse(routing_receipt=receipt(), approved_paths=[path], external_scope=True)
    assert verify_external_task_packet(req, plan["requirement_digest"], packet)
    assert main(args + ["--external-task", "--approved-requirement-digest", "b" * 64]) == 2


def test_cross_domain_branch_claims_are_disjoint():
    from delivery.external_task import external_task_packet

    suggestion = suggest_domains(PROBLEM)
    route = json.loads(
        json.dumps(
            asdict(
                lock_routing(
                    PROBLEM,
                    suggestion.digest,
                    primary_domain="airline",
                    secondary_domains=("healthcare",),
                    override=True,
                )
            )
        )
    )
    paths = ["backend/app/routers/flight_search.py", "backend/app/routers/healthcare.py"]
    req = parse(routing_receipt=route, approved_paths=paths, external_scope=True)
    packet = external_task_packet(req, req.digest)
    assert [task["domains"] for task in packet["tasks"]] == [["airline"], ["healthcare"]]
    assert len({task["branch"] for task in packet["tasks"]}) == 2
