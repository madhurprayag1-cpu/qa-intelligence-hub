"""Schema-based API fuzz testing driven by the FastAPI OpenAPI contract.

Hand-written API tests check the inputs someone thought of. This gate lets
Schemathesis generate requests from ``/openapi.json`` (boundary values, empty
and oversized strings, wrong types, huge integers) and reports operations
that answer with a server error (5xx) or a response that breaks the
documented schema. The OpenAPI breaking-change gate
(``qa-engine/openapi_diff.py``) guards the contract between revisions; this
gate checks that the running API actually honours it.

Two commands::

    # Fuzz a local API (see .github/workflows/api-fuzz.yml)
    python qa-engine/api_fuzz.py run --base-url http://127.0.0.1:8000 \\
        --report-dir test-results/api-fuzz

    # Compare the Schemathesis JSON report with the known-issue list
    python qa-engine/api_fuzz.py report \\
        --run-report test-results/api-fuzz/schemathesis.json \\
        --output-json test-results/api-fuzz/summary.json \\
        --output-markdown test-results/api-fuzz/summary.md

Configuration lives in ``.qa/api-fuzz.json`` (checks, phases, examples,
excluded operations with a reason). Findings that are already understood are
listed with a reason in ``.qa/api-fuzz-known-issues.json``; only findings
missing from that list are "new" and fail ``report`` (exit 1). A known issue
that no longer reproduces is reported as resolved so the list can shrink.

Exit codes: ``run`` returns Schemathesis' own exit code (0 clean, 1 failures
found, other values are errors); ``report`` returns 0 when there is no new
finding, 1 on a new finding, 2 on bad input.

Safety:
- Fuzzing sends write requests (POST/PUT) with random data, so the base URL
  must be loopback, or a host named in ``API_FUZZ_ALLOWED_HOSTS``. Never point
  it at a shared or production deployment.
- The bearer token comes from the API's own synthetic demo session; no
  credential is read from the environment or written to the reports
  (Schemathesis prints it as ``[Filtered]``).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / ".qa" / "api-fuzz.json"
DEFAULT_KNOWN_ISSUES = REPO_ROOT / ".qa" / "api-fuzz-known-issues.json"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
RUN_REPORT_NAME = "schemathesis.json"
JUNIT_REPORT_NAME = "schemathesis-junit.xml"
# Written by ``run`` next to the run report: how the cases were generated.
GENERATION_NAME = "generation.json"
TOKEN_TIMEOUT_SECONDS = 10


class FuzzConfigError(ValueError):
    """Configuration, report or target that cannot be used."""


@dataclass(frozen=True)
class Finding:
    code: str
    title: str
    severity: str
    operation: str

    @property
    def id(self) -> str:
        return f"{self.code}::{self.operation}"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _load_json(path: Path, what: str) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FuzzConfigError(f"Cannot read {what} {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise FuzzConfigError(f"{what} {path} must be a JSON object")
    return data


def load_config(path: Path) -> Dict[str, Any]:
    config = _load_json(path, "fuzz config")
    for key in ("schema_path", "auth_token_path", "checks", "phases", "max_examples"):
        if key not in config:
            raise FuzzConfigError(f"fuzz config {path} is missing '{key}'")
    for entry in config.get("excluded_operations", []):
        if not entry.get("path") or not entry.get("reason"):
            raise FuzzConfigError("every excluded operation needs a 'path' and a 'reason'")
    return config


def load_known_issues(path: Path) -> Dict[str, Dict[str, Any]]:
    """Returns known issues keyed by finding id (``CODE::METHOD /path``)."""
    data = _load_json(path, "known-issue list")
    known: Dict[str, Dict[str, Any]] = {}
    for entry in data.get("known_issues", []):
        code, operation, reason = entry.get("code"), entry.get("operation"), entry.get("reason")
        if not code or not operation or not reason:
            raise FuzzConfigError("every known issue needs 'code', 'operation' and 'reason'")
        known[f"{code}::{operation}"] = entry
    return known


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def allowed_hosts() -> Set[str]:
    extra = os.environ.get("API_FUZZ_ALLOWED_HOSTS", "")
    return LOOPBACK_HOSTS | {h.strip().lower() for h in extra.split(",") if h.strip()}


def validate_base_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise FuzzConfigError(f"base URL must be http(s)://host[:port], got {base_url!r}")
    if parts.hostname.lower() not in allowed_hosts():
        raise FuzzConfigError(
            f"refusing to fuzz {parts.hostname}: fuzzing writes random data, so only loopback "
            "hosts (or API_FUZZ_ALLOWED_HOSTS) are allowed"
        )
    return base_url.rstrip("/")


def fetch_demo_token(base_url: str, token_path: str) -> str:
    request = urllib.request.Request(f"{base_url}{token_path}", data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=TOKEN_TIMEOUT_SECONDS) as response:  # noqa: S310 - host validated
        payload = json.loads(response.read().decode("utf-8"))
    token = payload.get("access_token")
    if not token:
        raise FuzzConfigError(f"{token_path} returned no access_token")
    return token


def build_command(
    config: Dict[str, Any],
    base_url: str,
    token: str,
    report_dir: Path,
    seed: Optional[int] = None,
) -> List[str]:
    """Builds the ``schemathesis run`` command line from the config."""
    command = [
        sys.executable,
        "-m",
        "schemathesis.cli",
        "run",
        f"{base_url}{config['schema_path']}",
        "--header",
        f"Authorization: Bearer {token}",
        "--checks",
        ",".join(config["checks"]),
        "--phases",
        ",".join(config["phases"]),
        "--max-examples",
        str(config["max_examples"]),
        "--workers",
        str(config.get("workers", 1)),
        "--request-timeout",
        str(config.get("request_timeout_seconds", 10)),
        "--report",
        "json,junit",
        "--report-json-path",
        str(report_dir / RUN_REPORT_NAME),
        "--report-junit-path",
        str(report_dir / JUNIT_REPORT_NAME),
        "--no-color",
    ]
    # Pull requests replay the same deterministic cases, so a new finding is
    # caused by the change, not by luck. Scheduled runs pass a fresh seed to
    # explore further; their findings carry the seed to reproduce them.
    command += ["--generation-deterministic"] if seed is None else ["--seed", str(seed)]
    for entry in config.get("excluded_operations", []):
        command += ["--exclude-path", entry["path"]]
    return command


def run(args: argparse.Namespace) -> int:
    config = load_config(Path(args.config))
    base_url = validate_base_url(args.base_url)
    report_dir = Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    token = fetch_demo_token(base_url, config["auth_token_path"])
    command = build_command(config, base_url, token, report_dir, seed=args.seed)
    (report_dir / GENERATION_NAME).write_text(json.dumps({"seed": args.seed}) + "\n", encoding="utf-8")
    return subprocess.run(command, check=False).returncode  # noqa: S603 - fixed argv, no shell


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def findings_from_report(report: Dict[str, Any]) -> List[Finding]:
    if "failures" not in report or "operations" not in report:
        raise FuzzConfigError("not a Schemathesis JSON run report (no 'failures'/'operations')")
    findings = {
        Finding(
            code=failure.get("code", "?"),
            title=failure.get("title", ""),
            severity=failure.get("severity", "unknown"),
            operation=operation,
        )
        for failure in report["failures"]
        for operation in failure.get("operations", [])
    }
    return sorted(findings, key=lambda f: (f.code, f.operation))


def classify(
    findings: Iterable[Finding], known: Dict[str, Dict[str, Any]]
) -> Tuple[List[Finding], List[Finding], List[str]]:
    """Splits findings into (new, known) and lists known ids that did not reproduce."""
    new, matched = [], []
    seen: Set[str] = set()
    for finding in findings:
        seen.add(finding.id)
        (matched if finding.id in known else new).append(finding)
    resolved = sorted(set(known) - seen)
    return new, matched, resolved


def build_summary(
    report: Dict[str, Any], known: Dict[str, Dict[str, Any]], seed: Optional[int] = None
) -> Dict[str, Any]:
    new, matched, resolved = classify(findings_from_report(report), known)
    errors = report.get("errors", [])
    return {
        "status": "fail" if new or errors else "pass",
        # None = deterministic cases (Schemathesis still records an unused seed).
        "seed": seed,
        "complete": report.get("complete"),
        "operations": report.get("operations", {}),
        "test_cases": report.get("test_cases", {}),
        "new_findings": [asdict(f) | {"id": f.id} for f in new],
        "known_findings": [asdict(f) | {"id": f.id, "reason": known[f.id]["reason"]} for f in matched],
        "resolved_known_issues": resolved,
        "errors": errors,
    }


def render_markdown(summary: Dict[str, Any]) -> str:
    ops, cases = summary["operations"], summary["test_cases"]
    icon = "✅" if summary["status"] == "pass" else "❌"
    lines = [
        f"## {icon} API schema fuzzing",
        "",
        f"Operations tested: {ops.get('tested', '?')}/{ops.get('total', '?')} · "
        f"generated test cases: {cases.get('generated', '?')} · "
        f"generation: {'seed ' + str(summary['seed']) if summary['seed'] is not None else 'deterministic'}",
        "",
        f"New findings: **{len(summary['new_findings'])}** · known: {len(summary['known_findings'])} · "
        f"known but not reproduced: {len(summary['resolved_known_issues'])}",
    ]
    if summary["new_findings"]:
        lines += ["", "### New findings", "", "| Code | Problem | Severity | Operation |", "|---|---|---|---|"]
        lines += [
            f"| {f['code']} | {f['title']} | {f['severity']} | `{f['operation']}` |" for f in summary["new_findings"]
        ]
        lines += ["", "Reproduce with the `curl` lines in the job log, or `st replay <id>` locally."]
    if summary["errors"]:
        lines += ["", f"### Run errors ({len(summary['errors'])})", ""]
        lines += [f"- {json.dumps(e)[:300]}" for e in summary["errors"]]
    if summary["known_findings"]:
        lines += ["", "<details><summary>Known findings</summary>", ""]
        lines += [f"- `{f['id']}`: {f['reason']}" for f in summary["known_findings"]]
        lines += ["", "</details>"]
    if summary["resolved_known_issues"]:
        lines += [
            "",
            "Known issues not reproduced in this run (remove them from `.qa/api-fuzz-known-issues.json` once fixed):",
            "",
        ]
        lines += [f"- `{i}`" for i in summary["resolved_known_issues"]]
    return "\n".join(lines) + "\n"


def report(args: argparse.Namespace) -> int:
    run_report = _load_json(Path(args.run_report), "Schemathesis run report")
    known = load_known_issues(Path(args.known_issues))
    generation = Path(args.run_report).with_name(GENERATION_NAME)
    seed = _load_json(generation, "generation record").get("seed") if generation.exists() else None
    summary = build_summary(run_report, known, seed=seed)
    if args.output_json:
        Path(args.output_json).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(summary)
    if args.output_markdown:
        Path(args.output_markdown).write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if summary["status"] == "pass" else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run", help="fuzz a local API with Schemathesis")
    run_cmd.add_argument("--base-url", required=True)
    run_cmd.add_argument("--report-dir", required=True)
    run_cmd.add_argument("--config", default=str(DEFAULT_CONFIG))
    run_cmd.add_argument(
        "--seed",
        type=int,
        default=None,
        help="random exploration with this seed (default: deterministic cases)",
    )

    report_cmd = sub.add_parser("report", help="compare a run report with the known issues")
    report_cmd.add_argument("--run-report", required=True)
    report_cmd.add_argument("--known-issues", default=str(DEFAULT_KNOWN_ISSUES))
    report_cmd.add_argument("--output-json")
    report_cmd.add_argument("--output-markdown")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        return run(args) if args.command == "run" else report(args)
    except FuzzConfigError as exc:
        print(f"api_fuzz: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
