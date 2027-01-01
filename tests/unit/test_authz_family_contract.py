"""Reference-only synthetic oracle cases; never an approved release registry."""

import hashlib
import json
import xml.etree.ElementTree as ET

import pytest


PRIOR = "a" * 40
NATIVE = "b" * 40
PATH = "tests/security/test_authz_matrix.py"
CLASS = "tests.security.test_authz_matrix"
ROLES = ("anonymous", "passenger", "qa_engineer", "release_manager", "admin")
SITES = {
    "path": PATH,
    "entry": 516,
    "observation": 521,
    "authorization": 530,
    "allowed_handler": 533,
    "owner_success": 540,
    "native_allowed": 532,
    "native_denied": 543,
    "native_handler": 536,
    "native_owner": 541,
}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _descriptor_digest(value):
    return _digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def _descriptor():
    return {
        "schema_version": 1,
        "contract_id": "synthetic-review-harness-authz",
        "policy_revision": PRIOR,
        "capture_revision": NATIVE,
        "known_gaps": [],
        "source_sites": dict(SITES),
        "routes": [
            {
                "route_template": "GET /public",
                "inventory_class": "Public read-only",
                "kind": "public",
                "roles": [],
                "staff": [],
            },
            {
                "route_template": "GET /owned",
                "inventory_class": "Sensitive read / disabled",
                "kind": "owner",
                "roles": [],
                "staff": [],
            },
            {
                "route_template": "POST /staff",
                "inventory_class": "Privileged / disabled",
                "kind": "roles",
                "roles": ["qa_engineer"],
                "staff": [],
            },
        ],
    }


def _observations():
    """Explicit fixture oracle, intentionally not invoking candidate policy helpers."""
    obs = []
    for mode in ("edge", "app"):
        for route in ("GET /public", "GET /owned", "POST /staff"):
            identities = (*ROLES, "other_passenger") if mode == "app" and route == "GET /owned" else ROLES
            for identity in identities:
                if route == "GET /public":
                    status, allowed, edge_shape = 200, True, None
                elif mode == "edge" and route == "GET /owned":
                    status, allowed, edge_shape = 404, False, True
                elif mode == "edge":
                    status, allowed, edge_shape = 403, False, None
                elif route == "GET /owned":
                    allowed = identity in ("passenger", "admin")
                    status, edge_shape = (200 if allowed else 404), None
                else:
                    allowed = identity in ("qa_engineer", "admin")
                    status, edge_shape = (422 if allowed else 403), None
                obs.append(
                    {
                        "schema_version": 1,
                        "fixture": "synthetic_authz_matrix",
                        "mode": mode,
                        "route_template": route,
                        "identity_label": identity,
                        "http_status": status,
                        "edge_not_found_shape": edge_shape,
                        "expected_allowed": allowed,
                        "observed_not_denied": allowed,
                        "source": {"path": PATH, "line": SITES["observation"]},
                    }
                )
    return obs


def _bundle(observations, *, mutate_case=None, mutate_event=None):
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite", tests=str(len(observations)), errors="0", failures="0", skipped="0")
    events = []

    def event(**kwargs):
        events.append({"schema_version": 1, "sequence": len(events) + 1, **kwargs})

    for o in observations:
        mode, route, identity = (o[k] for k in ("mode", "route_template", "identity_label"))
        name = f"test_authz_matrix[{mode}|{route}|{identity}]"
        nodeid = f"{PATH}::{name}"
        case = ET.SubElement(suite, "testcase", classname=CLASS, name=name, time="0.01")
        properties = ET.SubElement(case, "properties")
        ET.SubElement(properties, "property", name="qa_authz_observation_v1", value=json.dumps(o))
        if mutate_case:
            mutate_case(case, o)
        stage = {
            "event": "stage",
            "nodeid": nodeid,
            "junit_identity": [CLASS, name],
            "outcome": "passed",
            "duration_seconds": 0.01,
            "source": {"path": PATH, "line": SITES["entry"]},
            "assertion_pass_events_since_previous_stage": 0,
        }
        event(**stage, stage="setup")
        compares = [(SITES["authorization"], o["observed_not_denied"], o["expected_allowed"])]
        if o["expected_allowed"]:
            compares.append((SITES["allowed_handler"], True, True))
            if mode == "app" and route == "GET /owned":
                compares.append((SITES["owner_success"], True, True))
        for line, actual, expected in compares:
            item = {
                "event": "synthetic_comparison",
                "nodeid": nodeid,
                "comparison": "typed_equality",
                "actual": actual,
                "expected": expected,
                "passed": actual == expected,
                "source": {"path": PATH, "line": line},
            }
            if mutate_event:
                replacement = mutate_event(item, o)
                if replacement is None:
                    continue
                item = replacement
            event(**item)
            native_sites = {
                SITES["authorization"]: SITES["native_allowed"] if o["expected_allowed"] else SITES["native_denied"],
                SITES["allowed_handler"]: SITES["native_handler"],
                SITES["owner_success"]: SITES["native_owner"],
            }
            event(event="assertion_pass", nodeid=nodeid, source={"path": PATH, "line": native_sites[line]})
        event(**stage, stage="call")
        event(**stage, stage="teardown")
    event(event="session_finish", exitstatus=0, stage_reports=3 * len(observations))
    raw = ET.tostring(root)
    event_raw = ("\n".join(json.dumps(e, sort_keys=True) for e in events) + "\n").encode()
    return raw, event_raw


def _audit(*, descriptor=None, observations=None, mutate_case=None, mutate_event=None, **overrides):
    from authz_family_contract import audit_authz_family

    descriptor = descriptor if descriptor is not None else _descriptor()
    observations = observations if observations is not None else _observations()
    report, events = _bundle(observations, mutate_case=mutate_case, mutate_event=mutate_event)
    args = {
        "descriptor": descriptor,
        "trusted_descriptor_sha256": _descriptor_digest(descriptor),
        "trusted_contract_id": descriptor["contract_id"],
        "trusted_policy_revision": PRIOR,
        "trusted_route_count": 3,
        "trusted_case_count": 31,
        "verified_native_revision": NATIVE,
        "report": report,
        "events": events,
        "verified_report_sha256": _digest(report),
        "verified_events_sha256": _digest(events),
    }
    args.update(overrides)
    return audit_authz_family(**args)


def test_reviewed_rule_families_and_exact_native_case_inventory():
    outcome = _audit()
    assert outcome.complete
    assert outcome.required_cases == outcome.observed_cases == outcome.verified_cases == 31
    assert not outcome.blockers


@pytest.mark.parametrize(
    "field,value",
    [
        ("trusted_descriptor_sha256", "0" * 64),
        ("trusted_contract_id", "wrong"),
        ("trusted_policy_revision", "x" * 40),
        ("verified_native_revision", "c" * 40),
        ("verified_report_sha256", "0" * 64),
        ("verified_events_sha256", "0" * 64),
        ("trusted_route_count", 2),
        ("trusted_case_count", 30),
    ],
)
def test_stale_or_unpinned_trust_inputs_fail_closed(field, value):
    assert not _audit(**{field: value}).complete


@pytest.mark.parametrize("change", ["new_route", "duplicate_route", "unknown_role", "unknown_kind", "known_gap"])
def test_changed_policy_descriptor_does_not_inherit_trust(change):
    descriptor = _descriptor()
    if change == "new_route":
        descriptor["routes"].append(
            {
                "route_template": "GET /new",
                "inventory_class": "Public read-only",
                "kind": "public",
                "roles": [],
                "staff": [],
            }
        )
    elif change == "duplicate_route":
        descriptor["routes"].append(descriptor["routes"][0])
    elif change == "unknown_role":
        descriptor["routes"][2]["roles"] = ["external"]
    elif change == "unknown_kind":
        descriptor["routes"][0]["kind"] = "unknown"
    else:
        descriptor["known_gaps"] = ["unexpected gap"]
    assert not _audit(descriptor=descriptor).complete


@pytest.mark.parametrize("change", ["missing", "extra", "duplicate", "unknown_identity", "malformed_shape"])
def test_exact_tuple_and_observation_schema_fail_closed(change):
    data = _observations()
    if change == "missing":
        data.pop()
    elif change == "extra":
        data.append({**data[0], "route_template": "GET /new"})
    elif change == "duplicate":
        data.append(dict(data[0]))
    elif change == "unknown_identity":
        data[0]["identity_label"] = "external"
    else:
        data[0]["private_body"] = "do not allow"
    assert not _audit(observations=data).complete


@pytest.mark.parametrize(
    "status,edge_shape,allowed,observed",
    [
        (403, None, False, False),  # wrong claimed expected denied on public route
        (429, None, True, True),
        (500, None, True, True),
        (200, True, True, True),  # shape only at edge 404
        (999, None, True, True),
        (404, True, True, True),  # exact edge-404 denial, claimed allowed
    ],
)
def test_independent_outcome_recomputation_rejects_wrong_policy_or_http_status(status, edge_shape, allowed, observed):
    data = _observations()
    data[0].update(
        http_status=status, edge_not_found_shape=edge_shape, expected_allowed=allowed, observed_not_denied=observed
    )
    assert not _audit(observations=data).complete


def test_owner_404_and_non_2xx_are_not_allowed_owner_success():
    for status in (404, 422):
        data = _observations()
        owner = next(
            x
            for x in data
            if x["mode"] == "app" and x["route_template"] == "GET /owned" and x["identity_label"] == "passenger"
        )
        owner["http_status"] = status
        assert not _audit(observations=data).complete


def test_edge_404_wrong_shape_is_not_denial():
    data = _observations()
    item = next(x for x in data if x["mode"] == "edge" and x["route_template"] == "GET /owned")
    item["edge_not_found_shape"] = False
    assert not _audit(observations=data).complete


@pytest.mark.parametrize("change", ["wrong_source", "wrong_node", "wrong_operator", "wrong_value", "missing_event"])
def test_native_comparison_binding_is_exact(change):
    def mutate(event, observation):
        if (
            observation["route_template"] == "GET /public"
            and observation["mode"] == "edge"
            and observation["identity_label"] == "anonymous"
        ):
            if event["source"]["line"] != SITES["authorization"]:
                return event
            if change == "wrong_source":
                event["source"] = {"path": PATH, "line": 1}
            elif change == "wrong_node":
                event["nodeid"] += "forged"
            elif change == "wrong_operator":
                event["comparison"] = "greater"
            elif change == "wrong_value":
                event["actual"] = 1
            else:
                return None
        return event

    assert not _audit(mutate_event=mutate).complete


def test_duplicate_property_and_wrong_observation_source_rejected():
    def duplicate(case, observation):
        if observation["route_template"] == "GET /public" and observation["identity_label"] == "anonymous":
            props = case.find("properties")
            ET.SubElement(props, "property", name="qa_authz_observation_v1", value=json.dumps(observation))

    assert not _audit(mutate_case=duplicate).complete
    data = _observations()
    data[0]["source"] = {"path": PATH, "line": 1}
    assert not _audit(observations=data).complete


@pytest.mark.parametrize(
    "change", ["missing_assert", "extra_assert", "foreign_node", "comparison_order", "bool_sequence"]
)
def test_native_assertion_and_comparison_integrity(change):
    observations = _observations()
    report, raw = _bundle(observations)
    events = [json.loads(line) for line in raw.splitlines()]
    node = events[0]["nodeid"]
    indices = [i for i, e in enumerate(events) if e.get("nodeid") == node and e.get("event") == "assertion_pass"]
    comparisons = [
        i for i, e in enumerate(events) if e.get("nodeid") == node and e.get("event") == "synthetic_comparison"
    ]
    if change == "missing_assert":
        events.pop(indices[0])
    elif change == "extra_assert":
        events.insert(indices[0], dict(events[indices[0]]))
    elif change == "foreign_node":
        events.insert(indices[0], {**events[comparisons[0]], "nodeid": "tests/other.py::test_other"})
    elif change == "comparison_order":
        first, second = comparisons[:2]
        events[first], events[second] = events[second], events[first]
    for i, event in enumerate(events):
        event["sequence"] = i + 1
    if change == "bool_sequence":
        events[0]["sequence"] = True
    modified = ("\n".join(json.dumps(e) for e in events) + "\n").encode()
    assert not _audit(report=report, events=modified, verified_events_sha256=_digest(modified)).complete
