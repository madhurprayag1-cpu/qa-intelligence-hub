"""Read-only inventory of native test evidence and missing semantic proof.

No runtime operands, raw logs, test source contents, or inferred expected values
are emitted. AST literal-equality locations are optional review candidates only.
"""

from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from export_test_history import read_sidecar, safe_id
from per_case_evidence import make_manifest, read_json

SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"[a-f0-9]{64}")
RUNNERS = {
    "pytest": "pytest_execution_events",
    "playwright": "playwright_step_events",
    "vitest": "vitest_runner_events",
}
DOMAINS = {"airline", "healthcare", "fintech", "ecommerce", "telecom", "platform"}
STATUSES = ("verified", "partial", "unverified")


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(value: Any) -> bool:
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def safe_source(value: Any, *, require_line: bool = True) -> dict | None:
    if not isinstance(value, dict):
        return None
    path = value.get("path") or value.get("file")
    line = value.get("line")
    if (
        not isinstance(path, str)
        or re.fullmatch(r"(?:tests|backend/tests|frontend/src)/[A-Za-z0-9_./-]+", path) is None
        or any(part in {"", ".", "..", "node_modules", ".venv"} for part in path.split("/"))
    ):
        return None
    if type(line) is not int or line < 1:
        if require_line:
            return None
        line = None
    return {"path": path, "line": line}


def source_domain(source: dict | None) -> str:
    """Only explicit domain source path components are attributable."""
    if source:
        matches = set(source["path"].lower().split("/")) & (DOMAINS - {"platform"})
        if len(matches) == 1:
            return matches.pop()
    return "unclassified"


def public_identity(raw: str, runner: str) -> tuple[str, bool]:
    if safe_id(raw):
        return raw, False
    return f"{runner}::redacted-id-{hashlib.sha256(raw.encode()).hexdigest()[:32]}", True


def valid_comparison(proof: Any) -> bool:
    """Accept only implemented synthetic scalar or native HTTP status equality."""
    if not isinstance(proof, dict) or proof.get("kind") != "assertion" or not safe_source(proof):
        return False
    try:
        actual, expected = json.loads(proof["actual"]), json.loads(proof["expected"])
    except (KeyError, ValueError, TypeError):
        return False

    def scalar(value: Any) -> bool:
        return type(value) is bool or (type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1_000_000)

    description = proof.get("description")
    if description in {"Native HTTP status equality: passed", "Native HTTP status equality: failed"}:
        if (
            type(actual) is not int
            or type(expected) is not int
            or not (100 <= actual <= 599 and 100 <= expected <= 599)
        ):
            return False
        return description == (
            "Native HTTP status equality: passed" if actual == expected else "Native HTTP status equality: failed"
        )
    if not scalar(actual) or not scalar(expected):
        return False
    passed = type(actual) is type(expected) and actual == expected
    return description == ("Synthetic typed equality: passed" if passed else "Synthetic typed equality: failed")


def normalized_record(row: dict, revision: str) -> dict:
    ident = row.get("test_id")
    stable = row.get("stable_test_id") or ident
    require(isinstance(ident, str) and isinstance(stable, str), "Missing test identity")
    runner = ident.split("::", 1)[0]
    require(runner in RUNNERS and stable.startswith(f"{runner}::"), "Ambiguous runner identity")
    require(row.get("commit_sha") == revision, "Stale record revision")
    outcome = row.get("status")
    require(outcome in {"PASS", "FAIL", "SKIPPED"}, "Unknown native case outcome")
    source = safe_source(row.get("recorded_source"), require_line=False)
    evidence_present = (
        digest(row.get("evidence_report_sha256"))
        and digest(row.get("evidence_events_sha256"))
        and row.get("evidence_level") == RUNNERS[runner]
        and source is not None
        and bool(row.get("proof_items"))
    )
    gap = row.get("evidence_gap") is True or (outcome == "PASS" and not evidence_present)
    proof = row.get("proof_items")
    comparisons = [p for p in proof if valid_comparison(p)] if isinstance(proof, list) else []
    # Current emitters only support partial synthetic proof. A claimed
    # "verified" flag/digest is not independent completeness evidence.
    semantic = "unverified"
    if evidence_present and comparisons and not gap:
        semantic = "partial"
    public_id, redacted = public_identity(stable, runner)
    domain = row.get("domain")
    return {
        "stable_id": public_id,
        "_identity": stable,
        "identity_redacted": redacted,
        "identity_kind": "stable" if row.get("stable_test_id") else "legacy_exact",
        "runner": runner,
        "domain": domain if domain in DOMAINS else "unclassified",
        "source": source,
        "source_line_unavailable": source is not None and source["line"] is None,
        "outcome": outcome,
        "evidence_gap": gap,
        "semantic": semantic,
        "recorded_execution": bool(evidence_present),
        "actual_assertion_events": None,
        "synthetic_comparison_events": sum(
            str(p.get("description", "")).startswith("Synthetic typed equality:") for p in comparisons
        )
        if evidence_present
        else 0,
        "native_http_comparison_events": sum(
            str(p.get("description", "")).startswith("Native HTTP status equality:") for p in comparisons
        )
        if evidence_present
        else 0,
    }


def load_snapshot(manifest_path: Path, revision: str) -> tuple[dict, list[dict]]:
    manifest = read_json(manifest_path.read_bytes())
    require(isinstance(manifest, dict), "Invalid snapshot manifest")
    require(manifest.get("commit_sha") == revision, "Stale snapshot revision")
    source = manifest.get("source")
    require(isinstance(source, dict) and source.get("tested_revision") == revision, "Snapshot source revision mismatch")
    run = manifest.get("run_id")
    require(
        isinstance(run, str) and re.fullmatch(r"RUN-CI-[0-9]+-[A-F0-9]{8}(?:-A[0-9]+)?", run),
        "Invalid snapshot identity",
    )
    native_run, attempt = source.get("workflow_run_id"), source.get("run_attempt")
    require(
        type(native_run) is int and native_run > 0 and type(attempt) is int and attempt > 0,
        "Invalid native snapshot identity",
    )
    expected_run = f"RUN-CI-{native_run}-{revision[:8].upper()}" + (f"-A{attempt}" if attempt > 1 else "")
    require(run == expected_run, "Native snapshot run mismatch")
    filename = run + ".json.gz.b64"
    require(manifest.get("records_file") == f".qa/evidence/{filename}", "Unexpected snapshot filename")
    snapshot = read_sidecar(manifest_path.parent / filename, manifest)
    require(
        snapshot.get("source") == source and snapshot.get("commit_sha") == revision and snapshot.get("run_id") == run,
        "Snapshot content identity mismatch",
    )
    rows = snapshot.get("records")
    require(
        isinstance(rows, list) and rows and len(rows) == manifest.get("total_tests") == snapshot.get("total_tests"),
        "Invalid snapshot case count",
    )
    for status, key in (("PASS", "passed_tests"), ("FAIL", "failed_tests"), ("SKIPPED", "skipped_tests")):
        require(
            sum(isinstance(r, dict) and r.get("status") == status for r in rows)
            == snapshot.get(key)
            == manifest.get(key),
            "Snapshot outcome counts conflict",
        )
    require(all(isinstance(row, dict) for row in rows), "Malformed record")
    meta = {
        "scope": "exact snapshot; not live production",
        "revision": revision,
        "run_id": run,
        "run_attempt": source.get("run_attempt"),
        "domain_policy": "recorded snapshot taxonomy",
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
    }
    return meta, [normalized_record(row, revision) for row in rows]


def load_native(manifest_path: Path, report: Path, events: Path, revision: str) -> tuple[dict, list[dict]]:
    manifest = read_json(manifest_path.read_bytes())
    require(isinstance(manifest, dict) and manifest.get("revision") == revision, "Stale native manifest revision")
    runner = manifest.get("runner")
    require(runner in RUNNERS, "Unknown native runner")
    # Recompute the exact native manifest from original runner artifacts. Do not
    # trust a hand-authored manifest or a green aggregate alone.
    rebuilt = make_manifest(
        report.read_bytes(),
        runner=runner,
        revision=revision,
        run_id=manifest["run_id"],
        run_attempt=manifest["run_attempt"],
        job=manifest["job"],
        project=manifest.get("project"),
        events=events.read_bytes(),
    )
    require(rebuilt == manifest, "Native report, manifest or event identity mismatch")
    rows = []
    for case in rebuilt["cases"]:
        ident = f"{runner}::" + "::".join(case["identity"])
        public_id, redacted = public_identity(ident, runner)
        evidence = case.get("execution_evidence", {})
        source = safe_source(evidence.get("source"), require_line=False)
        correlated = evidence.get("level") == RUNNERS[runner] and source is not None
        assertion_count = evidence.get("assertion_pass_events", evidence.get("assertion_steps"))
        # The native manifest records executed assertions but not validated
        # synthetic operands. Never infer semantic proof from counts alone.
        rows.append(
            {
                "stable_id": public_id,
                "_identity": ident,
                "identity_redacted": redacted,
                "identity_kind": "exact_native_run",
                "runner": runner,
                "domain": source_domain(source),
                "source": source,
                "source_line_unavailable": source is not None and source["line"] is None,
                "outcome": case["status"],
                "semantic": "unverified",
                "evidence_gap": not correlated,
                "recorded_execution": correlated,
                "actual_assertion_events": assertion_count if type(assertion_count) is int else None,
                "synthetic_comparison_events": 0,
                "native_http_comparison_events": 0,
            }
        )
    meta = {
        "scope": "isolated local native runner artifacts; not full CI or production",
        "revision": revision,
        "run_id": manifest["run_id"],
        "run_attempt": manifest["run_attempt"],
        "domain_policy": "explicit named path components only; remaining unclassified",
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "report_sha256": manifest["report_sha256"],
        "events_sha256": manifest["events_sha256"],
    }
    return meta, rows


def literal_candidates(root: Path, source: dict, parsed: dict[Path, ast.AST | None]) -> list[dict]:
    """Static AST locations of literal equality only; no operands are emitted."""
    path = root / source["path"]
    if path.suffix != ".py" or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        return []
    if path not in parsed:
        try:
            content = subprocess.check_output(
                ["git", "-C", str(root), "show", f"HEAD:{source['path']}"], stderr=subprocess.DEVNULL
            )
            parsed[path] = ast.parse(content.decode("utf-8")) if len(content) <= 2_000_000 else None
        except (OSError, SyntaxError, UnicodeError, subprocess.CalledProcessError):
            parsed[path] = None
    tree = parsed[path]
    if tree is None:
        return []
    # Match the recorded test function line (decorators are part of a function).
    funcs = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and min([n.lineno] + [d.lineno for d in n.decorator_list]) <= source["line"] <= (n.end_lineno or n.lineno)
    ]
    if len(funcs) != 1:
        return []
    matches = []
    for n in ast.walk(funcs[0]):
        if (
            isinstance(n, ast.Assert)
            and isinstance(n.test, ast.Compare)
            and len(n.test.ops) == 1
            and isinstance(n.test.ops[0], ast.Eq)
        ):
            lhs, rhs = n.test.left, n.test.comparators[0]
            if any(isinstance(v, ast.Constant) and type(v.value) in (int, bool) for v in (lhs, rhs)):
                matches.append(
                    {"path": source["path"], "line": n.lineno, "kind": "static_literal_equality_candidate_not_proof"}
                )
    return matches


def audit(meta: dict, rows: list[dict], *, repo: Path | None = None) -> dict:
    require(bool(rows), "Empty inventory")
    seen = set()
    grouped_runner: dict[str, collections.Counter] = {}
    grouped_domain: dict[str, collections.Counter] = {}
    totals: collections.Counter = collections.Counter()
    missing = []
    candidates: dict[tuple[str, int], dict] = {}
    parsed: dict[Path, ast.AST | None] = {}
    for row in rows:
        ident = row["_identity"]
        require(ident not in seen, "Duplicate or ambiguous stable case identity")
        seen.add(ident)
        for counts in (
            totals,
            grouped_runner.setdefault(row["runner"], collections.Counter()),
            grouped_domain.setdefault(row["domain"], collections.Counter()),
        ):
            counts["cases"] += 1
            counts[row["semantic"]] += 1
            counts["evidence_gaps"] += int(row["evidence_gap"])
            counts["recorded_execution"] += int(row["recorded_execution"])
            counts["source_line_unavailable"] += int(row["source_line_unavailable"])
            counts["native_" + row["outcome"].lower()] += 1
        if row["semantic"] != "verified":
            public = {k: v for k, v in row.items() if k != "_identity"}
            missing.append(public)
            if repo and row["runner"] == "pytest" and row["source"] and row["source"]["line"] is not None:
                for candidate in literal_candidates(repo, row["source"], parsed):
                    candidates[(candidate["path"], candidate["line"])] = candidate
    keys = (
        "cases",
        *STATUSES,
        "evidence_gaps",
        "recorded_execution",
        "source_line_unavailable",
        "native_pass",
        "native_fail",
        "native_skipped",
    )

    def format_counts(c):
        return {key: c[key] for key in keys}

    return {
        "schema_version": 1,
        "provenance": meta,
        "counts": format_counts(totals),
        "by_runner": {k: format_counts(v) for k, v in sorted(grouped_runner.items())},
        "by_domain": {k: format_counts(v) for k, v in sorted(grouped_domain.items())},
        "missing_semantic_proof": sorted(missing, key=lambda row: row["stable_id"]),
        "static_review_candidates_not_proof": sorted(candidates.values(), key=lambda row: (row["path"], row["line"])),
        "limitations": [
            "Semantic scores describe captured evidence, not correctness of all product behavior.",
            "Literal-equality source locations are proposals only; never measured runtime proof.",
            "A missing source line is separately reported, not a missing runner event; semantic comparisons require a real line.",
            "Missing/unsafe identities are redacted; source domains are not inferred beyond declared policy.",
        ],
    }


def markdown(data: dict) -> str:
    provenance = data["provenance"]
    counts = data["counts"]
    lines = [
        "# Deterministic semantic proof inventory",
        "",
        f"Scope: {provenance['scope']}",
        f"Revision: `{provenance['revision']}`.",
        "",
        f"- Native observed cases: {counts['cases']}",
        f"- Semantic verified / partial / unverified: {counts['verified']} / {counts['partial']} / {counts['unverified']}",
        f"- Correlated execution evidence: {counts['recorded_execution']}; evidence gaps: {counts['evidence_gaps']}",
        f"- Runner source file recorded but exact line unavailable: {counts['source_line_unavailable']}",
        f"- Native reported PASS / FAIL / SKIPPED: {counts['native_pass']} / {counts['native_fail']} / {counts['native_skipped']}",
        f"- Static review candidates (not proof): {len(data['static_review_candidates_not_proof'])}",
        "",
        "| Runner | Cases | Verified | Partial | Unverified | Gaps | Line unavailable |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for runner, value in data["by_runner"].items():
        lines.append(
            f"| {runner} | {value['cases']} | {value['verified']} | {value['partial']} | {value['unverified']} | {value['evidence_gaps']} | {value['source_line_unavailable']} |"
        )
    lines += [
        "",
        "Domain assignment: " + provenance["domain_policy"],
        "",
        "| Domain | Cases | Verified | Partial | Unverified | Gaps | Line unavailable |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for domain, value in data["by_domain"].items():
        lines.append(
            f"| {domain} | {value['cases']} | {value['verified']} | {value['partial']} | {value['unverified']} | {value['evidence_gaps']} | {value['source_line_unavailable']} |"
        )
    lines += ["", "## Limits", *["- " + item for item in data["limitations"]], ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--review-source-root", type=Path)
    parser.add_argument(
        "--local-synthetic",
        action="store_true",
        help="Label a known isolated local synthetic snapshot, not native GitHub CI",
    )
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-markdown", type=Path, required=True)
    args = parser.parse_args()
    try:
        require(SHA.fullmatch(args.revision), "Invalid expected revision")
        if args.report or args.events:
            require(args.report and args.events, "Both native report and events required")
            meta, rows = load_native(args.manifest, args.report, args.events, args.revision)
        else:
            meta, rows = load_snapshot(args.manifest, args.revision)
        if args.local_synthetic:
            meta["scope"] = "isolated local synthetic runner snapshot; not full GitHub CI or production"
        if args.review_source_root:
            observed = subprocess.check_output(
                ["git", "-C", str(args.review_source_root), "rev-parse", "HEAD"], text=True
            ).strip()
            require(observed == args.revision, "Stale source checkout")
        result = audit(meta, rows, repo=args.review_source_root)
        args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        args.output_markdown.write_text(markdown(result))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.CalledProcessError) as exc:
        print(f"Inventory unavailable: {type(exc).__name__}")
        return 1
    print(f"Inventoried {result['counts']['cases']} exact observed cases. Static candidates are not proof.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
