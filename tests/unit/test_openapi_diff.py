"""Unit tests for the OpenAPI breaking-change gate (qa-engine/openapi_diff.py)."""

import copy
import json

import pytest

import openapi_diff as od


def _spec():
    return {
        "openapi": "3.1.0",
        "paths": {
            "/bookings/{booking_id}": {
                "get": {
                    "parameters": [
                        {"name": "booking_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                        {"name": "expand", "in": "query", "required": False, "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Booking"}}}},
                        "404": {"description": "not found"},
                    },
                },
            },
            "/bookings": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/BookingCreate"}}},
                    },
                    "responses": {
                        "201": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Booking"}}}}
                    },
                }
            },
        },
        "components": {
            "schemas": {
                "Booking": {
                    "type": "object",
                    "required": ["id", "status"],
                    "properties": {
                        "id": {"type": "integer"},
                        "status": {"type": "string", "enum": ["CONFIRMED", "CANCELLED"]},
                        "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                        "legs": {"type": "array", "items": {"$ref": "#/components/schemas/Leg"}},
                    },
                },
                "Leg": {"type": "object", "required": ["flight"], "properties": {"flight": {"type": "string"}}},
                "BookingCreate": {
                    "type": "object",
                    "required": ["flight_id"],
                    "properties": {
                        "flight_id": {"type": "integer", "minimum": 1},
                        "cabin": {"type": "string", "enum": ["ECONOMY", "BUSINESS"]},
                        "remarks": {"anyOf": [{"type": "string", "maxLength": 200}, {"type": "null"}]},
                    },
                },
            }
        },
    }


def _rules(base, head, level=od.BREAKING):
    return sorted(f.rule for f in od.compare_specs(base, head) if f.level == level)


def test_identical_specs_have_no_findings():
    assert od.compare_specs(_spec(), _spec()) == []


def test_removed_path_and_operation_are_breaking():
    head = _spec()
    del head["paths"]["/bookings"]
    assert _rules(_spec(), head) == ["path-removed"]


def test_added_path_is_info_only():
    head = _spec()
    head["paths"]["/new"] = {"get": {"responses": {"200": {}}}}
    assert _rules(_spec(), head) == []
    assert _rules(_spec(), head, od.INFO) == ["path-added"]


@pytest.mark.parametrize(
    "mutate, rule",
    [
        (
            lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["parameters"][1].update(required=True),
            "parameter-became-required",
        ),
        (lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["parameters"].pop(1), "parameter-removed"),
        (
            lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["parameters"].append(
                {"name": "tenant", "in": "header", "required": True, "schema": {"type": "string"}}
            ),
            "required-parameter-added",
        ),
        (lambda s: s["components"]["schemas"]["Booking"]["properties"].pop("status"), "response-property-removed"),
        (
            lambda s: s["components"]["schemas"]["Booking"]["required"].remove("status"),
            "response-property-became-optional",
        ),
        (lambda s: s["components"]["schemas"]["Booking"]["properties"]["id"].update(type="string"), "type-changed"),
        (
            lambda s: s["components"]["schemas"]["Booking"]["properties"]["status"]["enum"].append("PENDING"),
            "response-enum-value-added",
        ),
        (
            lambda s: s["components"]["schemas"]["Booking"]["properties"].update(
                id={"anyOf": [{"type": "integer"}, {"type": "null"}]}
            ),
            "response-became-nullable",
        ),
        (lambda s: s["components"]["schemas"]["Leg"]["properties"].pop("flight"), "response-property-removed"),
        (
            lambda s: s["components"]["schemas"]["BookingCreate"]["required"].append("cabin"),
            "request-property-became-required",
        ),
        (
            lambda s: s["components"]["schemas"]["BookingCreate"]["properties"]["cabin"]["enum"].remove("BUSINESS"),
            "request-enum-value-removed",
        ),
        (
            lambda s: s["components"]["schemas"]["BookingCreate"]["properties"]["flight_id"].update(minimum=10),
            "request-constraint-tightened",
        ),
        (
            lambda s: s["components"]["schemas"]["BookingCreate"]["properties"].update(
                remarks={"type": "string", "maxLength": 200}
            ),
            "request-null-no-longer-accepted",
        ),
        (lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["responses"].pop("200"), "success-response-removed"),
        (lambda s: s["paths"]["/bookings/{booking_id}"]["get"].update(security=[{"bearer": []}]), "security-added"),
    ],
)
def test_breaking_rules(mutate, rule):
    head = copy.deepcopy(_spec())
    mutate(head)
    assert rule in _rules(_spec(), head)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["components"]["schemas"]["Booking"]["properties"].update(extra={"type": "string"}),
        lambda s: s["components"]["schemas"]["BookingCreate"]["properties"].update(promo={"type": "string"}),
        lambda s: s["components"]["schemas"]["BookingCreate"]["required"].remove("flight_id"),
        lambda s: s["components"]["schemas"]["BookingCreate"]["properties"]["cabin"]["enum"].append("FIRST"),
        lambda s: s["components"]["schemas"]["BookingCreate"]["properties"]["flight_id"].update(minimum=0),
        lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["responses"].pop("404"),
        lambda s: s["paths"]["/bookings/{booking_id}"]["get"]["parameters"].append(
            {"name": "lang", "in": "query", "required": False, "schema": {"type": "string"}}
        ),
    ],
)
def test_backward_compatible_changes_do_not_block(mutate):
    head = copy.deepcopy(_spec())
    mutate(head)
    assert _rules(_spec(), head) == []


def test_recursive_schema_terminates():
    spec = _spec()
    spec["components"]["schemas"]["Leg"]["properties"]["next"] = {"$ref": "#/components/schemas/Leg"}
    assert od.compare_specs(spec, copy.deepcopy(spec)) == []


def test_allowlist_approves_only_listed_ids(tmp_path):
    head = copy.deepcopy(_spec())
    del head["paths"]["/bookings"]
    head["components"]["schemas"]["Booking"]["required"].remove("status")
    findings = od.compare_specs(_spec(), head)
    removed = next(f for f in findings if f.rule == "path-removed")

    allowlist = tmp_path / "allow.json"
    allowlist.write_text(
        json.dumps(
            {
                "approved_breaking_changes": [
                    {"id": removed.id, "reason": "endpoint retired, UI migrated"},
                    {"id": "stale::GET /x::operation", "reason": "old"},
                ]
            }
        )
    )
    report = od.build_report(findings, od.load_allowlist(allowlist))
    assert not report["passed"]
    assert [r["rule"] for r in report["approved"]] == ["path-removed"]
    assert [r["rule"] for r in report["blocking"]] == ["response-property-became-optional"]
    assert report["unused_allowlist_entries"] == ["stale::GET /x::operation"]


def test_allowlist_entry_without_reason_is_rejected(tmp_path):
    allowlist = tmp_path / "allow.json"
    allowlist.write_text(json.dumps({"approved_breaking_changes": [{"id": "x", "reason": " "}]}))
    with pytest.raises(od.ContractError):
        od.load_allowlist(allowlist)


def test_normalise_drops_environment_specific_fields():
    spec = {**_spec(), "info": {"version": "9.9"}, "servers": [{"url": "https://x"}]}
    assert set(od.normalise(spec)) == {"openapi", "paths", "components"}


def test_cli_exit_codes(tmp_path):
    base, head, empty_allow = tmp_path / "base.json", tmp_path / "head.json", tmp_path / "allow.json"
    base.write_text(json.dumps(_spec()))
    broken = _spec()
    del broken["paths"]["/bookings"]
    head.write_text(json.dumps(broken))
    empty_allow.write_text(json.dumps({"approved_breaking_changes": []}))
    report = tmp_path / "r.json"

    assert od.main(["diff", "--base", str(base), "--head", str(base), "--allowlist", str(empty_allow)]) == 0
    assert (
        od.main(
            [
                "diff",
                "--base",
                str(base),
                "--head",
                str(head),
                "--allowlist",
                str(empty_allow),
                "--output-json",
                str(report),
            ]
        )
        == 1
    )
    assert json.loads(report.read_text())["summary"]["blocking"] == 1
    assert od.main(["diff", "--base", str(tmp_path / "missing.json"), "--head", str(head)]) == 2
