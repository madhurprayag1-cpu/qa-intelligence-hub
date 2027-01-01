"""Independent, deny-default reference oracle for synthetic authorization matrix.

This module never imports the candidate application or its policy test code.
The calling release control must independently attest and pin every trust input.
This is not a release authorization or an approved semantic registry.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any
import xml.etree.ElementTree as ET

from per_case_evidence import EvidenceError, attach_execution_events, parse_junit, read_json

_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_ROUTE = re.compile(r"(?:GET|POST|PUT|PATCH|DELETE) /[A-Za-z0-9_{}./-]*")
_TEST_PATH = "tests/security/test_authz_matrix.py"
_TEST_CLASS = "tests.security.test_authz_matrix"
_TEST_PREFIX = "test_authz_matrix["
_OBS_PROPERTY = "qa_authz_observation_v1"
_IDENTITIES = ("anonymous", "passenger", "qa_engineer", "release_manager", "admin")
_ROLES = frozenset(("passenger", "qa_engineer", "release_manager"))
_PUBLIC = frozenset(("Public read-only", "Public action"))
_CLASSES = _PUBLIC | {
    "Authenticated read",
    "Privileged / disabled",
    "Sensitive read / disabled",
    "Public read-only / disabled",
}
_SOURCE_FIELDS = {
    "path",
    "entry",
    "observation",
    "authorization",
    "allowed_handler",
    "owner_success",
    "native_allowed",
    "native_denied",
    "native_handler",
    "native_owner",
}
_OBS_FIELDS = {
    "schema_version",
    "fixture",
    "mode",
    "route_template",
    "identity_label",
    "http_status",
    "edge_not_found_shape",
    "expected_allowed",
    "observed_not_denied",
    "source",
}


@dataclass(frozen=True)
class AuthorizationCoverage:
    required_cases: int
    observed_cases: int
    verified_cases: int
    blockers: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return (
            self.required_cases > 0
            and self.required_cases == self.observed_cases == self.verified_cases
            and not self.blockers
        )


class _ContractError(ValueError):
    pass


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise _ContractError(message)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _valid_pattern(value: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _source_matches(value: Any, path: str, line: int) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"path", "line"}
        and value["path"] == path
        and type(value["line"]) is int
        and value["line"] == line
    )


def _reviewed_inventory(
    descriptor: Any,
    *,
    trusted_descriptor_sha256: str,
    trusted_contract_id: str,
    trusted_policy_revision: str,
    trusted_route_count: int,
    trusted_case_count: int,
    verified_native_revision: str,
) -> tuple[dict[tuple[str, str, str], dict], dict]:
    _require(
        isinstance(descriptor, dict)
        and set(descriptor)
        == {
            "schema_version",
            "contract_id",
            "policy_revision",
            "capture_revision",
            "known_gaps",
            "source_sites",
            "routes",
        }
        and type(descriptor.get("schema_version")) is int
        and descriptor["schema_version"] == 1,
        "Invalid independently reviewed descriptor schema",
    )
    _require(
        _valid_pattern(trusted_descriptor_sha256, _DIGEST)
        and _digest(json.dumps(descriptor, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
        == trusted_descriptor_sha256
        and isinstance(trusted_contract_id, str)
        and bool(trusted_contract_id)
        and descriptor["contract_id"] == trusted_contract_id
        and _valid_pattern(trusted_policy_revision, _SHA)
        and _valid_pattern(verified_native_revision, _SHA)
        and trusted_policy_revision != verified_native_revision
        and descriptor["policy_revision"] == trusted_policy_revision
        and descriptor["capture_revision"] == verified_native_revision,
        "Trusted contract, policy revision or native capture revision mismatch",
    )
    _require(descriptor["known_gaps"] == [], "Known authorization gaps prevent verification")
    sites = descriptor["source_sites"]
    _require(
        isinstance(sites, dict)
        and set(sites) == _SOURCE_FIELDS
        and sites["path"] == _TEST_PATH
        and all(type(sites[key]) is int and sites[key] > 0 for key in _SOURCE_FIELDS - {"path"})
        and len(set(sites[key] for key in _SOURCE_FIELDS - {"path"})) == len(_SOURCE_FIELDS) - 1,
        "Invalid independently reviewed source sites",
    )
    routes = descriptor["routes"]
    _require(
        type(trusted_route_count) is int
        and trusted_route_count > 0
        and type(trusted_case_count) is int
        and trusted_case_count > 0
        and isinstance(routes, list)
        and len(routes) == trusted_route_count,
        "Trusted route/case inventory count mismatch",
    )
    expected: dict[tuple[str, str, str], dict] = {}
    seen = set()
    for rule in routes:
        _require(
            isinstance(rule, dict)
            and set(rule) == {"route_template", "inventory_class", "kind", "roles", "staff"}
            and _valid_pattern(rule["route_template"], _ROUTE)
            and all(part not in {".", ".."} for part in rule["route_template"].split(" ", 1)[1].split("/"))
            and isinstance(rule["inventory_class"], str)
            and rule["inventory_class"] in _CLASSES
            and isinstance(rule["kind"], str)
            and rule["kind"] in ("public", "authenticated", "roles", "owner"),
            "Malformed authorization policy rule",
        )
        route, kind = rule["route_template"], rule["kind"]
        _require(route not in seen, "Duplicate reviewed route")
        seen.add(route)
        for field in ("roles", "staff"):
            values = rule[field]
            _require(
                isinstance(values, list)
                and all(isinstance(role, str) and role in _ROLES for role in values)
                and len(values) == len(set(values)),
                "Unknown or duplicate reviewed role",
            )
        _require(
            (kind == "roles" or not rule["roles"]) and (kind == "owner" or not rule["staff"]),
            "Role list incompatible with reviewed rule kind",
        )
        for mode in ("edge", "app"):
            identities = (*_IDENTITIES, "other_passenger") if mode == "app" and kind == "owner" else _IDENTITIES
            for identity in identities:
                expected[(mode, route, identity)] = rule
    _require(len(expected) == trusted_case_count, "Trusted case inventory count mismatch")
    return expected, sites


def _expected_allowed(mode: str, identity: str, rule: dict) -> bool:
    """Replicate documented rule semantics independently, not candidate helpers."""
    if mode == "edge":
        return rule["inventory_class"] in _PUBLIC or (
            rule["inventory_class"] == "Authenticated read" and identity != "anonymous"
        )
    if rule["kind"] == "public":
        return True
    if identity == "anonymous":
        return False
    if rule["kind"] == "authenticated":
        return True
    if rule["kind"] == "roles":
        return identity == "admin" or identity in rule["roles"]
    # Owner-policy identities include the separate other-passenger role.
    return identity in ("passenger", "admin") or identity in rule["staff"]


def _observation(
    raw: Any,
    *,
    expected: dict[tuple[str, str, str], dict],
    sites: dict,
) -> tuple[tuple[str, str, str], dict[int, tuple[bool, bool]], set[int]]:
    _require(
        isinstance(raw, dict)
        and set(raw) == _OBS_FIELDS
        and type(raw["schema_version"]) is int
        and raw["schema_version"] == 1
        and raw["fixture"] == "synthetic_authz_matrix"
        and _source_matches(raw["source"], _TEST_PATH, sites["observation"])
        and all(isinstance(raw[key], str) for key in ("mode", "route_template", "identity_label"))
        and type(raw["http_status"]) is int
        and 100 <= raw["http_status"] <= 599
        and type(raw["expected_allowed"]) is bool
        and type(raw["observed_not_denied"]) is bool,
        "Malformed synthetic observation",
    )
    key = (raw["mode"], raw["route_template"], raw["identity_label"])
    _require(key in expected, "Unreviewed or unexpected authorization tuple")
    mode, _, identity = key
    status, shape, rule = raw["http_status"], raw["edge_not_found_shape"], expected[key]
    _require(
        type(shape) is bool if mode == "edge" and status == 404 else shape is None,
        "Invalid edge 404 observation shape",
    )
    allowed = _expected_allowed(mode, identity, rule)
    denied = status in (401, 403) or (
        status == 404 and ((mode == "app" and rule["kind"] == "owner") or (mode == "edge" and shape is True))
    )
    actual_allowed = not denied
    _require(raw["expected_allowed"] is allowed, "Candidate expected authorization disagrees with reviewed rule")
    _require(raw["observed_not_denied"] is actual_allowed, "Claimed observation disagrees with actual HTTP status")
    _require(actual_allowed is allowed, "Authorization outcome mismatch")
    comparisons = {sites["authorization"]: (actual_allowed, allowed)}
    assertions = {sites["native_allowed"] if allowed else sites["native_denied"]}
    if allowed:
        working = status < 500 and status not in (405, 429)
        _require(working, "Allowed probe did not reach working handler")
        comparisons[sites["allowed_handler"]] = (working, True)
        assertions.add(sites["native_handler"])
        if mode == "app" and rule["kind"] == "owner":
            owner_success = 200 <= status < 300
            _require(owner_success, "Allowed owner probe did not return 2xx")
            comparisons[sites["owner_success"]] = (owner_success, True)
            assertions.add(sites["native_owner"])
    return key, comparisons, assertions


def _native_case_name(key: tuple[str, str, str]) -> str:
    return _TEST_PREFIX + "|".join(key) + "]"


def _check_native_case(
    events: list[dict],
    *,
    name: str,
    comparisons: dict[int, tuple[bool, bool]],
    assertions: set[int],
    sites: dict,
) -> None:
    stages = [event for event in events if event.get("event") == "stage"]
    _require(
        [event.get("stage") for event in stages] == ["setup", "call", "teardown"]
        and all(
            event.get("outcome") == "passed"
            and event.get("junit_identity") == [_TEST_CLASS, name]
            and _source_matches(event.get("source"), _TEST_PATH, sites["entry"])
            and not event.get("expected_failure")
            for event in stages
        ),
        "Missing, nonpassing or wrongly sourced native attempt",
    )
    _require(
        not any(event.get("event") in {"subtest", "http_status_comparison"} for event in events),
        "Unexpected native case comparison or subtest",
    )
    raw_comparisons = [event for event in events if event.get("event") == "synthetic_comparison"]
    captured = []
    for event in raw_comparisons:
        _require(
            event.get("comparison") == "typed_equality"
            and event.get("passed") is True
            and type(event.get("actual")) is bool
            and type(event.get("expected")) is bool
            and isinstance(event.get("source"), dict)
            and type(event["source"].get("line")) is int,
            "Malformed or nonpassing native comparison",
        )
        line = event["source"]["line"]
        _require(
            line in comparisons
            and _source_matches(event["source"], _TEST_PATH, line)
            and stages[0]["sequence"] < event["sequence"] < stages[1]["sequence"],
            "Unexpected or unbound comparison source/attempt",
        )
        captured.append((line, event["actual"], event["expected"]))
    wanted = [(line, actual, expected) for line, (actual, expected) in comparisons.items()]
    _require(Counter(captured) == Counter(wanted), "Missing, duplicate or inconsistent native comparison")
    # The matrix's original business assertions must also have truly executed.
    # Fixture/helper assertions elsewhere are not silently treated as business
    # contract assertions; they retain their native runner provenance only.
    binding = {
        sites["native_allowed"]: sites["authorization"],
        sites["native_denied"]: sites["authorization"],
        sites["native_handler"]: sites["allowed_handler"],
        sites["native_owner"]: sites["owner_success"],
    }
    seen_assertions = []
    for event in events:
        src = event.get("source")
        if (
            event.get("event") == "assertion_pass"
            and isinstance(src, dict)
            and src.get("path") == _TEST_PATH
            and type(src.get("line")) is int
            and src["line"] in binding
        ):
            line = src["line"]
            _require(
                line in assertions
                and stages[0]["sequence"] < event["sequence"] < stages[1]["sequence"]
                and any(
                    comparison["source"]["line"] == binding[line] and comparison["sequence"] < event["sequence"]
                    for comparison in raw_comparisons
                ),
                "Unexpected native assertion source or ordering",
            )
            seen_assertions.append(line)
    _require(Counter(seen_assertions) == Counter(assertions), "Missing or duplicate native business assertion")
    sequence = []
    for line in comparisons:
        native_line = next(site for site in assertions if binding[site] == line)
        sequence.extend((("synthetic_comparison", line), ("assertion_pass", native_line)))
    actual_sequence = []
    for event in events:
        src = event.get("source")
        if (
            isinstance(src, dict)
            and src.get("path") == _TEST_PATH
            and type(src.get("line")) is int
            and (event.get("event"), src["line"]) in sequence
        ):
            actual_sequence.append((event["event"], src["line"]))
    _require(actual_sequence == sequence, "Native business comparison/assertion order mismatch")


def audit_authz_family(
    *,
    descriptor: dict,
    trusted_descriptor_sha256: str,
    trusted_contract_id: str,
    trusted_policy_revision: str,
    trusted_route_count: int,
    trusted_case_count: int,
    verified_native_revision: str,
    report: bytes,
    events: bytes,
    verified_report_sha256: str,
    verified_events_sha256: str,
) -> AuthorizationCoverage:
    """Evaluate exact authorization tuples from separately attested raw artifacts.

    The caller must obtain the native revision, report/event digests and trusted
    prior-main descriptor from outside the candidate. Passing hashes from an
    untrusted report back into this function is not independent attestation.
    Additional standalone tests in the report are not coverage of this family.
    """
    required = trusted_case_count if type(trusted_case_count) is int and trusted_case_count > 0 else 0
    try:
        expected, sites = _reviewed_inventory(
            descriptor,
            trusted_descriptor_sha256=trusted_descriptor_sha256,
            trusted_contract_id=trusted_contract_id,
            trusted_policy_revision=trusted_policy_revision,
            trusted_route_count=trusted_route_count,
            trusted_case_count=trusted_case_count,
            verified_native_revision=verified_native_revision,
        )
        _require(
            type(report) is bytes
            and type(events) is bytes
            and 0 < len(report) <= 100_000_000
            and 0 < len(events) <= 200_000_000
            and _valid_pattern(verified_report_sha256, _DIGEST)
            and _valid_pattern(verified_events_sha256, _DIGEST)
            and _digest(report) == verified_report_sha256
            and _digest(events) == verified_events_sha256,
            "Native report/event artifact digest mismatch",
        )
        event_rows = [read_json(line) for line in events.splitlines() if line]
        _require(
            all(
                isinstance(row, dict)
                and type(row.get("schema_version")) is int
                and row["schema_version"] == 1
                and type(row.get("sequence")) is int
                and row["sequence"] > 0
                for row in event_rows
            ),
            "Malformed native event stream",
        )
        subtests = sum(row.get("event") == "subtest" and row.get("outcome") == "passed" for row in event_rows)
        native = parse_junit(report, passed_subtests=subtests)
        _require(len({tuple(row["identity"]) for row in native}) == len(native), "Duplicate native case identity")
        attach_execution_events(native, events, "pytest")
        xml = ET.fromstring(report)
    except _ContractError as exc:
        return AuthorizationCoverage(required, 0, 0, (str(exc),))
    except (EvidenceError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError, OverflowError):
        return AuthorizationCoverage(required, 0, 0, ("Malformed or nonpassing native evidence or descriptor",))

    blockers: Counter[str] = Counter()
    observed_names: set[str] = set()
    observed = 0
    verified_keys: set[tuple[str, str, str]] = set()
    by_node: dict[str, list[dict]] = defaultdict(list)
    bound_sites = set(sites.values()) - {sites["path"], sites["entry"], sites["observation"]}
    for event in event_rows:
        node = event.get("nodeid")
        if isinstance(node, str) and node.startswith(f"{_TEST_PATH}::{_TEST_PREFIX}"):
            by_node[node].append(event)
        else:
            src = event.get("source")
            if (
                event.get("event") in {"synthetic_comparison", "assertion_pass", "http_status_comparison"}
                and isinstance(src, dict)
                and src.get("path") == _TEST_PATH
                and type(src.get("line")) is int
                and src["line"] in bound_sites
            ):
                blockers["Authorization evidence source on unrelated native case"] += 1
    for case in xml.iter("testcase"):
        name, classname = case.get("name"), case.get("classname")
        properties = [prop for prop in case.findall("./properties/property") if prop.get("name") == _OBS_PROPERTY]
        if classname == _TEST_CLASS and isinstance(name, str) and name.startswith("test_authz_known_gap"):
            blockers["Known-gap case executed"] += 1
        in_family = classname == _TEST_CLASS and isinstance(name, str) and name.startswith(_TEST_PREFIX)
        if not in_family:
            if properties:
                blockers["Authorization observation on unrelated case"] += 1
            continue
        observed += 1
        if name in observed_names:
            blockers["Duplicate native authorization name"] += 1
            continue
        observed_names.add(name)
        try:
            _require(len(properties) == 1, "Missing or duplicate authorization observation")
            prop_value = properties[0].get("value")
            _require(isinstance(prop_value, str) and 0 < len(prop_value) <= 4096, "Malformed observation property")
            raw = read_json(prop_value.encode())
            key, comparisons, assertions = _observation(raw, expected=expected, sites=sites)
            _require(name == _native_case_name(key), "Authorization tuple and native case ID disagree")
            _require(key not in verified_keys, "Duplicate authorization tuple")
            _check_native_case(
                by_node.get(f"{_TEST_PATH}::{name}", []),
                name=name,
                comparisons=comparisons,
                assertions=assertions,
                sites=sites,
            )
            verified_keys.add(key)
        except _ContractError as exc:
            blockers[str(exc)] += 1
        except (EvidenceError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            blockers["Malformed authorization case evidence"] += 1
    if set(by_node) != {f"{_TEST_PATH}::{name}" for name in observed_names}:
        blockers["Unexpected or missing native authorization event identity"] += 1
    expected_names = {_native_case_name(key) for key in expected}
    if expected_names - observed_names:
        blockers["Required native authorization case missing"] += len(expected_names - observed_names)
    if observed_names - expected_names:
        blockers["Unreviewed native authorization case observed"] += len(observed_names - expected_names)
    if expected.keys() - verified_keys:
        blockers["Required authorization case not independently verified"] += len(expected.keys() - verified_keys)
    return AuthorizationCoverage(
        required,
        observed,
        len(verified_keys),
        tuple(f"{message} ({count})" for message, count in sorted(blockers.items())),
    )
