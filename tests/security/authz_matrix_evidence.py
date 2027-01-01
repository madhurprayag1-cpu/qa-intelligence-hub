"""Synthetic authorization-matrix observations, never a release oracle.

The existing test assertions remain authoritative for the native outcome.
These extra observations contain only reviewed route/role labels, status and
boolean predicates; response/credential/record contents are never serialized.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest

from tests.security.authz_matrix_policy import POLICY, identities


def make_authz_observation(
    *,
    mode: str,
    route_key: str,
    identity: str,
    response: Any,
    expected_allowed: bool,
    denied: bool,
) -> dict[str, Any]:
    """Allowlist the fixture labels and actual HTTP status; redact the body."""
    if mode not in ("edge", "app") or route_key not in POLICY or identity not in identities(mode, POLICY[route_key]):
        raise ValueError("Unknown synthetic authorization-matrix identity")
    status = response.status_code
    if type(status) is not int or not 100 <= status <= 599:
        raise ValueError("Invalid observed HTTP status")
    if type(expected_allowed) is not bool or type(denied) is not bool:
        raise TypeError("Authorization-matrix outcomes must be booleans")

    edge_not_found_shape = None
    if mode == "edge" and status == 404:
        try:
            edge_not_found_shape = response.json() == {"detail": "Not found"}
        except ValueError:
            edge_not_found_shape = False

    return {
        "schema_version": 1,
        "fixture": "synthetic_authz_matrix",
        "mode": mode,
        "route_template": route_key,
        "identity_label": identity,
        "http_status": status,
        "edge_not_found_shape": edge_not_found_shape,
        "expected_allowed": expected_allowed,
        "observed_not_denied": not denied,
    }


def _relative_source(request: pytest.FixtureRequest, caller: Any) -> dict[str, Any]:
    root = Path(request.config.rootpath).resolve()
    path = Path(caller.f_code.co_filename).resolve().relative_to(root).as_posix()
    if not path.startswith("tests/security/"):
        raise ValueError("Unexpected authorization evidence source")
    return {"path": path, "line": caller.f_lineno}


def record_authz_observation(
    request: pytest.FixtureRequest,
    *,
    mode: str,
    route_key: str,
    identity: str,
    response: Any,
    expected_allowed: bool,
    denied: bool,
) -> None:
    """Attach actual status and safe classification to the exact native testcase."""
    data = make_authz_observation(
        mode=mode,
        route_key=route_key,
        identity=identity,
        response=response,
        expected_allowed=expected_allowed,
        denied=denied,
    )
    frame = inspect.currentframe()
    caller = frame.f_back if frame else None
    try:
        if caller is None:
            raise RuntimeError("Cannot identify authorization observation source")
        data["source"] = _relative_source(request, caller)
    finally:
        del frame, caller
    request.node.user_properties.append(
        ("qa_authz_observation_v1", json.dumps(data, sort_keys=True, separators=(",", ":")))
    )


def record_authz_comparison(request: pytest.FixtureRequest, *, actual: bool, expected: bool) -> None:
    """Emit approved scalar-shaped observations immediately before the original assertion.

    The native test itself still asserts the original predicate, including the
    original diagnostic. This recording operation never replaces or catches that
    assertion and is deliberately not an independent policy oracle.
    """
    if type(actual) is not bool or type(expected) is not bool:
        raise TypeError("Authorization-matrix comparison operands must be booleans")
    reporter = request.config.pluginmanager.get_plugin("qa-case-evidence")
    if reporter is None:
        return
    frame = inspect.currentframe()
    caller = frame.f_back if frame else None
    try:
        if caller is None:
            raise RuntimeError("Cannot identify authorization comparison source")
        reporter.synthetic_comparison(
            request.node,
            actual=actual,
            expected=expected,
            passed=actual == expected,
            source=_relative_source(request, caller),
        )
    finally:
        del frame, caller
