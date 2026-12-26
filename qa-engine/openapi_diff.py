"""OpenAPI breaking-change gate.

Compares the API contract of a change against the contract on the base branch
and fails when a change would break an existing consumer (the React UI, API
tests or any external client). The contract is the FastAPI-generated OpenAPI
document, committed as ``.qa/openapi-baseline.json`` so every API change shows
up in review as a diff.

Rules (``breaking`` unless stated):

* operations: path or method removed; security added where there was none
* parameters: removed; added as required; optional became required
* request body: became required; media type removed; schema tightened
  (property became required, type changed, enum value removed, enum added,
  min/max constraints tightened, null no longer accepted, also in a union)
* responses: a 2xx status code removed; media type removed; schema loosened
  for consumers (property removed, property no longer required, type changed,
  enum value added, null now possible, also in a union of several types)

Added paths, operations, optional parameters and response properties are
reported as ``info``. An intentional breaking change is accepted only through
an entry in ``.qa/openapi-breaking-allowlist.json`` with a reason, which is
reviewed in the pull request like any other change.

Usage (see the backend job in ``.github/workflows/ci.yml``)::

    python qa-engine/openapi_diff.py export --output .qa/openapi-baseline.json
    python qa-engine/openapi_diff.py diff --base base.json --head head.json \\
        --allowlist .qa/openapi-breaking-allowlist.json \\
        --output-json report.json --output-markdown summary.md

Exit codes for ``diff``: 0 no unapproved breaking change, 1 unapproved
breaking change, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = REPO_ROOT / ".qa" / "openapi-baseline.json"
DEFAULT_ALLOWLIST = REPO_ROOT / ".qa" / "openapi-breaking-allowlist.json"
HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head", "trace")
# Request constraints that break clients when they become stricter.
LOWER_BOUNDS = ("minLength", "minimum", "exclusiveMinimum", "minItems")
UPPER_BOUNDS = ("maxLength", "maximum", "exclusiveMaximum", "maxItems")
# Schema keywords that list alternatives, one of which can be null.
UNIONS = ("anyOf", "oneOf")

BREAKING = "breaking"
INFO = "info"


class ContractError(ValueError):
    """Input that cannot be compared (unreadable or not an OpenAPI document)."""


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    operation: str
    location: str
    detail: str

    @property
    def id(self) -> str:
        return f"{self.rule}::{self.operation}::{self.location}"


# ---------------------------------------------------------------------------
# Spec loading and normalisation
# ---------------------------------------------------------------------------


def normalise(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Keeps only the consumer contract: paths, components and security.

    ``info`` (title, version) and ``servers`` depend on the environment, so
    they would make the baseline flap between local, CI and production.
    """
    if not isinstance(spec, dict) or "paths" not in spec:
        raise ContractError("not an OpenAPI document: missing 'paths'")
    keep = ("openapi", "paths", "components", "security")
    return {key: spec[key] for key in keep if key in spec}


def load_spec(path: Path) -> Dict[str, Any]:
    try:
        return normalise(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot read OpenAPI document {path}: {exc}") from exc


def dump_spec(spec: Dict[str, Any]) -> str:
    return json.dumps(spec, indent=2, sort_keys=True) + "\n"


def export_app_spec() -> Dict[str, Any]:
    """The live FastAPI contract (imports the backend application)."""
    for import_root in (REPO_ROOT, REPO_ROOT / "backend"):
        if str(import_root) not in sys.path:
            sys.path.insert(0, str(import_root))
    from app.main import app  # imported lazily: unit tests use plain dicts

    return normalise(app.openapi())


# ---------------------------------------------------------------------------
# Schema comparison
# ---------------------------------------------------------------------------


class SchemaResolver:
    """Resolves local ``#/components/...`` references of one document."""

    def __init__(self, spec: Dict[str, Any]):
        self._spec = spec

    def resolve(self, schema: Any) -> Tuple[Dict[str, Any], Optional[str]]:
        ref = None
        seen: Set[str] = set()
        while isinstance(schema, dict) and "$ref" in schema:
            ref = schema["$ref"]
            if ref in seen or not ref.startswith("#/"):
                break
            seen.add(ref)
            node: Any = self._spec
            for part in ref[2:].split("/"):
                node = node.get(part, {}) if isinstance(node, dict) else {}
            schema = node
        return (schema if isinstance(schema, dict) else {}), ref


def _accepts_null(schema: Any, resolver: SchemaResolver, seen: FrozenSet[str] = frozenset()) -> bool:
    """Whether null is valid here, directly or through a union member or a reference."""
    schema, ref = resolver.resolve(schema)
    if ref is not None:
        if ref in seen:
            return False  # a union that refers to itself adds nothing new
        seen = seen | {ref}
    types = schema.get("type")
    if types == "null" or (isinstance(types, list) and "null" in types) or schema.get("nullable"):
        return True
    return any(
        _accepts_null(variant, resolver, seen) for combinator in UNIONS for variant in schema.get(combinator) or []
    )


def _split_nullable(schema: Dict[str, Any], resolver: SchemaResolver) -> Tuple[Dict[str, Any], bool]:
    """Splits a schema into its non-null part and whether null is accepted.

    ``anyOf: [X, null]`` (Pydantic Optional) becomes X. A union of two or more
    types keeps its union without the null member: ``anyOf: [X, Y, null]``
    (an optional integer-or-float number) becomes ``anyOf: [X, Y]``.
    """
    nullable = _accepts_null(schema, resolver)
    for combinator in UNIONS:
        variants = schema.get(combinator)
        if isinstance(variants, list):
            non_null = [v for v in variants if not (isinstance(v, dict) and v.get("type") == "null")]
            if len(non_null) == len(variants):
                continue
            if len(non_null) == 1:
                inner, _ = resolver.resolve(non_null[0])
                return inner, nullable
            return {**schema, combinator: non_null}, nullable
    types = schema.get("type")
    if isinstance(types, list) and "null" in types:
        rest = [t for t in types if t != "null"]
        return {**schema, "type": rest[0] if len(rest) == 1 else rest}, nullable
    return schema, nullable


def _type_of(schema: Dict[str, Any]) -> Any:
    if "type" in schema:
        return schema["type"]
    for combinator in ("anyOf", "oneOf", "allOf"):
        if combinator in schema:
            return combinator
    return None


class SchemaComparer:
    """Walks a base and head schema in lockstep, in one direction."""

    def __init__(self, base_spec, head_spec, operation: str, direction: str, findings: List[Finding]):
        self.base = SchemaResolver(base_spec)
        self.head = SchemaResolver(head_spec)
        self.operation = operation
        self.request = direction == "request"
        self.findings = findings
        self._visited: Set[Tuple[Optional[str], Optional[str], str]] = set()

    def _add(self, rule: str, location: str, detail: str, level: str = BREAKING) -> None:
        self.findings.append(Finding(rule, level, self.operation, location, detail))

    def compare(self, base_schema: Any, head_schema: Any, location: str) -> None:
        base, base_ref = self.base.resolve(base_schema)
        head, head_ref = self.head.resolve(head_schema)
        key = (base_ref, head_ref, location if base_ref is None else "")
        if base_ref is not None and key in self._visited:
            return  # recursive schema already compared
        self._visited.add(key)

        base, base_nullable = _split_nullable(base, self.base)
        head, head_nullable = _split_nullable(head, self.head)
        self._compare_nullability(base_nullable, head_nullable, location)

        base_type, head_type = _type_of(base), _type_of(head)
        if base_type and head_type and base_type != head_type:
            self._add("type-changed", location, f"type {base_type!r} -> {head_type!r}")
            return
        self._compare_enum(base.get("enum"), head.get("enum"), location)
        if self.request:
            self._compare_constraints(base, head, location)
        self._compare_properties(base, head, location)
        if "items" in base and "items" in head:
            self.compare(base["items"], head["items"], f"{location}[]")
        if isinstance(base.get("additionalProperties"), dict) and isinstance(head.get("additionalProperties"), dict):
            self.compare(base["additionalProperties"], head["additionalProperties"], f"{location}{{}}")

    def _compare_nullability(self, base_nullable: bool, head_nullable: bool, location: str) -> None:
        if self.request and base_nullable and not head_nullable:
            self._add("request-null-no-longer-accepted", location, "null was accepted, now rejected")
        if not self.request and head_nullable and not base_nullable:
            self._add("response-became-nullable", location, "value can now be null")

    def _compare_enum(self, base_enum, head_enum, location: str) -> None:
        if self.request:
            if base_enum is None and head_enum is not None:
                self._add("request-enum-added", location, f"now restricted to {head_enum}")
            elif base_enum is not None and head_enum is not None:
                removed = [v for v in base_enum if v not in head_enum]
                if removed:
                    self._add("request-enum-value-removed", location, f"values no longer accepted: {removed}")
        elif base_enum is not None and head_enum is not None:
            added = [v for v in head_enum if v not in base_enum]
            if added:
                self._add("response-enum-value-added", location, f"new values clients may not handle: {added}")

    def _compare_constraints(self, base: Dict[str, Any], head: Dict[str, Any], location: str) -> None:
        for key in LOWER_BOUNDS:
            if _is_number(head.get(key)) and (not _is_number(base.get(key)) or head[key] > base[key]):
                self._add("request-constraint-tightened", location, f"{key} {base.get(key)} -> {head[key]}")
        for key in UPPER_BOUNDS:
            if _is_number(head.get(key)) and (not _is_number(base.get(key)) or head[key] < base[key]):
                self._add("request-constraint-tightened", location, f"{key} {base.get(key)} -> {head[key]}")
        if head.get("pattern") and head.get("pattern") != base.get("pattern"):
            self._add(
                "request-constraint-tightened", location, f"pattern {base.get('pattern')!r} -> {head['pattern']!r}"
            )

    def _compare_properties(self, base: Dict[str, Any], head: Dict[str, Any], location: str) -> None:
        base_props = base.get("properties") or {}
        head_props = head.get("properties") or {}
        base_required = set(base.get("required") or [])
        head_required = set(head.get("required") or [])
        for name in sorted(set(base_props) | set(head_props)):
            where = f"{location}.{name}"
            if name not in head_props:
                if self.request:
                    self._add("request-property-removed", where, "property no longer accepted", INFO)
                else:
                    self._add("response-property-removed", where, "property no longer returned")
            elif name not in base_props:
                if self.request and name in head_required:
                    self._add("request-property-became-required", where, "new required property")
                else:
                    self._add("property-added", where, "new optional property", INFO)
            else:
                if self.request and name in head_required and name not in base_required:
                    self._add("request-property-became-required", where, "optional property is now required")
                if not self.request and name in base_required and name not in head_required:
                    self._add("response-property-became-optional", where, "property may now be missing")
                self.compare(base_props[name], head_props[name], where)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Operation comparison
# ---------------------------------------------------------------------------


def _operations(spec: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    ops = {}
    for path, item in (spec.get("paths") or {}).items():
        for method in HTTP_METHODS:
            if isinstance(item, dict) and method in item:
                ops[f"{method.upper()} {path}"] = {**item[method], "_path_params": item.get("parameters", [])}
    return ops


def _parameters(op: Dict[str, Any], resolver: SchemaResolver) -> Dict[Tuple[str, str], Dict[str, Any]]:
    params = {}
    for raw in list(op.get("_path_params") or []) + list(op.get("parameters") or []):
        param, _ = resolver.resolve(raw)
        if "name" in param and "in" in param:
            params[(param["in"], param["name"])] = param
    return params


def _effective_security(op: Dict[str, Any], spec: Dict[str, Any]) -> List[Any]:
    return op.get("security", spec.get("security")) or []


def compare_operation(name: str, base_op, head_op, base_spec, head_spec) -> List[Finding]:
    findings: List[Finding] = []

    def add(rule, location, detail, level=BREAKING):
        findings.append(Finding(rule, level, name, location, detail))

    base_res, head_res = SchemaResolver(base_spec), SchemaResolver(head_spec)
    request = SchemaComparer(base_spec, head_spec, name, "request", findings)
    response = SchemaComparer(base_spec, head_spec, name, "response", findings)

    if not _effective_security(base_op, base_spec) and _effective_security(head_op, head_spec):
        add("security-added", "security", "operation now requires authentication")

    base_params, head_params = _parameters(base_op, base_res), _parameters(head_op, head_res)
    for key in sorted(set(base_params) | set(head_params)):
        where = f"parameter {key[0]}:{key[1]}"
        base_param, head_param = base_params.get(key), head_params.get(key)
        if head_param is None:
            add("parameter-removed", where, "parameter no longer accepted")
        elif base_param is None:
            if head_param.get("required"):
                add("required-parameter-added", where, "new required parameter")
            else:
                add("parameter-added", where, "new optional parameter", INFO)
        else:
            if head_param.get("required") and not base_param.get("required"):
                add("parameter-became-required", where, "optional parameter is now required")
            request.compare(base_param.get("schema", {}), head_param.get("schema", {}), where)

    _compare_request_body(base_op, head_op, base_res, head_res, request, add)
    _compare_responses(base_op, head_op, response, add)
    return findings


def _compare_request_body(base_op, head_op, base_res, head_res, request, add) -> None:
    base_body, _ = base_res.resolve(base_op.get("requestBody"))
    head_body, _ = head_res.resolve(head_op.get("requestBody"))
    if not head_body:
        return
    if not base_body:
        if head_body.get("required"):
            add("request-body-added", "requestBody", "operation now requires a body")
        return
    if head_body.get("required") and not base_body.get("required"):
        add("request-body-became-required", "requestBody", "body is now required")
    base_content = base_body.get("content") or {}
    head_content = head_body.get("content") or {}
    for media in sorted(base_content):
        if media not in head_content:
            add("request-media-type-removed", f"requestBody {media}", "media type no longer accepted")
        else:
            request.compare(
                base_content[media].get("schema", {}), head_content[media].get("schema", {}), f"requestBody {media}"
            )


def _compare_responses(base_op, head_op, response, add) -> None:
    base_responses = base_op.get("responses") or {}
    head_responses = head_op.get("responses") or {}
    for status in sorted(base_responses):
        if status not in head_responses:
            if str(status).startswith("2"):
                add("success-response-removed", f"response {status}", "status code no longer returned")
            continue
        base_resp, _ = response.base.resolve(base_responses[status])
        head_resp, _ = response.head.resolve(head_responses[status])
        base_content = base_resp.get("content") or {}
        head_content = head_resp.get("content") or {}
        for media in sorted(base_content):
            where = f"response {status} {media}"
            if media not in head_content:
                add("response-media-type-removed", where, "media type no longer returned")
            else:
                response.compare(base_content[media].get("schema", {}), head_content[media].get("schema", {}), where)


def compare_specs(base_spec: Dict[str, Any], head_spec: Dict[str, Any]) -> List[Finding]:
    base_ops, head_ops = _operations(base_spec), _operations(head_spec)
    base_paths = set((base_spec.get("paths") or {}))
    findings: List[Finding] = []
    for name in sorted(set(base_ops) | set(head_ops)):
        path = name.split(" ", 1)[1]
        if name not in head_ops:
            rule = "operation-removed" if path in (head_spec.get("paths") or {}) else "path-removed"
            findings.append(Finding(rule, BREAKING, name, "operation", "operation no longer exists"))
        elif name not in base_ops:
            rule = "operation-added" if path in base_paths else "path-added"
            findings.append(Finding(rule, INFO, name, "operation", "new operation"))
        else:
            findings.extend(compare_operation(name, base_ops[name], head_ops[name], base_spec, head_spec))
    return _dedupe(findings)


def _dedupe(findings: Iterable[Finding]) -> List[Finding]:
    unique: Dict[str, Finding] = {}
    for finding in findings:
        unique.setdefault(finding.id, finding)
    return list(unique.values())


# ---------------------------------------------------------------------------
# Allowlist and report
# ---------------------------------------------------------------------------


def load_allowlist(path: Optional[Path]) -> Dict[str, str]:
    """Maps finding id to the documented reason; every entry needs a reason."""
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot read allowlist {path}: {exc}") from exc
    allowed = {}
    for entry in data.get("approved_breaking_changes", []):
        if not entry.get("id") or not str(entry.get("reason", "")).strip():
            raise ContractError(f"allowlist entry needs 'id' and a non-empty 'reason': {entry}")
        allowed[entry["id"]] = entry["reason"]
    return allowed


def build_report(findings: List[Finding], allowlist: Dict[str, str]) -> Dict[str, Any]:
    breaking = [f for f in findings if f.level == BREAKING]
    blocking = [f for f in breaking if f.id not in allowlist]
    approved = [f for f in breaking if f.id in allowlist]
    found_ids = {f.id for f in findings}
    return {
        "passed": not blocking,
        "summary": {
            "breaking": len(breaking),
            "blocking": len(blocking),
            "approved": len(approved),
            "info": len(findings) - len(breaking),
        },
        "blocking": [dict(asdict(f), id=f.id) for f in blocking],
        "approved": [dict(asdict(f), id=f.id, reason=allowlist[f.id]) for f in approved],
        "info": [dict(asdict(f), id=f.id) for f in findings if f.level == INFO],
        "unused_allowlist_entries": sorted(set(allowlist) - found_ids),
    }


def render_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    verdict = "PASSED" if report["passed"] else "FAILED"
    lines = [
        f"## API breaking-change gate: {verdict}",
        "",
        f"Breaking: {s['breaking']} (blocking {s['blocking']}, approved {s['approved']}) · non-breaking: {s['info']}",
        "",
    ]
    for title, key in (("Blocking", "blocking"), ("Approved via allowlist", "approved"), ("Non-breaking", "info")):
        rows = report[key]
        if not rows:
            continue
        lines += [f"### {title}", "", "| Rule | Operation | Location | Detail |", "|---|---|---|---|"]
        lines += [f"| `{r['rule']}` | `{r['operation']}` | `{r['location']}` | {r['detail']} |" for r in rows]
        if key == "blocking":
            lines += ["", "Allowlist ids:", ""] + [f"- `{r['id']}`" for r in rows]
        lines.append("")
    if not report["passed"]:
        lines += [
            "Restore compatibility, or, if the break is intentional and consumers are updated, add each id",
            "to `.qa/openapi-breaking-allowlist.json` with a reason so the approval is reviewed.",
            "",
        ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cmd_export(args) -> int:
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(dump_spec(export_app_spec()), encoding="utf-8")
    print(f"OpenAPI contract written to {args.output}")
    return 0


def _cmd_diff(args) -> int:
    findings = compare_specs(load_spec(Path(args.base)), load_spec(Path(args.head)))
    report = build_report(findings, load_allowlist(Path(args.allowlist) if args.allowlist else None))
    markdown = render_markdown(report)
    if args.output_json:
        Path(args.output_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output_markdown:
        Path(args.output_markdown).write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if report["passed"] else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="write the application's OpenAPI contract")
    export.add_argument("--output", default=str(DEFAULT_BASELINE))
    diff = sub.add_parser("diff", help="report breaking changes from --base to --head")
    diff.add_argument("--base", required=True)
    diff.add_argument("--head", required=True)
    diff.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    diff.add_argument("--output-json")
    diff.add_argument("--output-markdown")
    args = parser.parse_args(argv)
    try:
        return _cmd_export(args) if args.command == "export" else _cmd_diff(args)
    except ContractError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
