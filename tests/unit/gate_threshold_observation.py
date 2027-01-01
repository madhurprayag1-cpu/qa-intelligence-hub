"""Opt-in native synthetic gate observations (not semantic proof on their own)."""

import inspect
import json
from pathlib import Path

from gate_family_reference import EVENT, PROPERTY, SOURCE, input_at_threshold


def decision(inp, result):
    values = {
        key: getattr(inp, key)
        for key in input_at_threshold("PRODUCTION_STRICT")
        if key != "untested_high_risk_requirements_count"
    }
    values["untested_high_risk_requirements_count"] = len(inp.untested_high_risk_requirements)
    return {
        "input": values,
        "result": {
            "passed": result.passed,
            "status": result.status,
            "policy": result.policy_name,
            "pass_rate": result.pass_rate,
            "failure_rate": result.failure_rate,
            "violations": result.violations,
        },
    }


def record(request, policy, calls):
    reporter = request.config.pluginmanager.get_plugin("qa-case-evidence")
    if reporter is None:
        return
    frame = inspect.currentframe()
    caller = frame.f_back if frame else None
    try:
        path = Path(caller.f_code.co_filename).resolve().relative_to(Path(request.config.rootpath).resolve()).as_posix()
        if path != SOURCE:
            raise ValueError("unexpected synthetic gate observation source")
        observation = {
            "schema_version": 1,
            "fixture": "synthetic_gate_threshold",
            "case": request.node.name,
            "policy": policy,
            "source": {"path": path, "line": caller.f_lineno},
            "calls": calls,
        }
    finally:
        del frame, caller
    value = json.dumps(observation, allow_nan=False, sort_keys=True, separators=(",", ":"))
    if len(value) > 8192:
        raise ValueError("synthetic gate observation exceeds bound")
    request.node.user_properties.append((PROPERTY, value))
    reporter._emit({"event": EVENT, "nodeid": request.node.nodeid, "observation": observation})
