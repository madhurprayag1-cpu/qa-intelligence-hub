"""Mutation testing gate: stage a mutmut run, score it, ratchet the floors.

Why staging: mutmut 3 names a mutant after its file path relative to the
project root (``qa-engine/quality_gate.py`` -> ``qa-engine.quality_gate``),
but the tests import ``quality_gate`` and ``app.core.auth``. The names never
match, so mutmut stops ("tests recorded trampoline hits but none match any
mutant key"). ``stage`` copies the tracked files into a work directory and
moves each source root under ``src/`` (``qa-engine`` -> ``src``,
``backend/app`` -> ``src/app``), where mutmut's names equal the import names.

Scope and floors live in ``.qa/mutation-policy.json``. A pull request mutates
only the critical modules it changes (``--changed-files``); a run without it
mutates them all (nightly).

Usage (see ``.github/workflows/mutation-testing.yml``)::

    git diff --name-only origin/main...HEAD > changed.txt
    python qa-engine/mutation_gate.py stage --work /tmp/mut --changed-files changed.txt
    (cd /tmp/mut && mutmut run)
    python qa-engine/mutation_gate.py report --work /tmp/mut \\
        --output-json mutation-report.json --output-markdown mutation-summary.md
    python qa-engine/mutation_gate.py ratchet --report mutation-report.json

Score = (killed + timeout) / (all mutants - skipped), as ``mutmut badge``
computes it, so a mutant with no covering test counts against the score.

Exit codes: 0 pass, 1 a module is below its floor or evidence is missing,
2 bad input (policy, scope or work directory).
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_POLICY = REPO_ROOT / ".qa" / "mutation-policy.json"
SUPPORTED_SCHEMA = 1
SCOPE_FILE = "mutation-scope.json"
MUTANTS_DIR = "mutants"
# Files mutmut itself needs in the work directory; never copied via also_copy.
RESERVED_TOP_LEVEL = {"src", "tests", "setup.cfg", MUTANTS_DIR, SCOPE_FILE}

# mutmut 3.10 exit codes (mutmut/stats.py: status_by_exit_code).
STATUS_BY_EXIT_CODE = {
    1: "killed",
    3: "killed",
    0: "survived",
    5: "no_tests",
    33: "no_tests",
    34: "skipped",
    36: "timeout",
    24: "timeout",
    -24: "timeout",
    152: "timeout",
    255: "timeout",
    37: "killed",  # 37 = caught by the type checker
}
DETECTED = ("killed", "timeout")


class MutationGateError(ValueError):
    """Input that cannot be evaluated (policy, scope or work directory)."""


@dataclass
class ModuleResult:
    path: str
    min_score: float
    counts: Dict[str, int] = field(default_factory=dict)
    score: Optional[float] = None
    passed: bool = False
    error: Optional[str] = None

    @property
    def scored_mutants(self) -> int:
        return sum(n for status, n in self.counts.items() if status != "skipped")


@dataclass
class MutationReport:
    passed: bool
    scope: str
    modules: List[ModuleResult]
    score: Optional[float]
    regressions: List[str]
    errors: List[str]
    ratchet_candidates: List[str]
    evaluated_at: str

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        for module, raw in zip(self.modules, data["modules"]):
            raw["scored_mutants"] = module.scored_mutants
        return data


# --------------------------------------------------------------------------- policy


def load_policy(path: Path = DEFAULT_POLICY) -> Dict[str, Any]:
    try:
        policy = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MutationGateError(f"cannot read mutation policy {path}: {exc}") from exc
    if policy.get("schema_version") != SUPPORTED_SCHEMA:
        raise MutationGateError(f"unsupported mutation policy schema_version: {policy.get('schema_version')!r}")
    modules = policy.get("modules")
    if not isinstance(modules, dict) or not modules:
        raise MutationGateError("mutation policy has no modules")
    for module, settings in modules.items():
        floor = settings.get("min_score") if isinstance(settings, dict) else None
        if not isinstance(floor, (int, float)) or not 0.0 <= floor <= 1.0:
            raise MutationGateError(f"{module}: min_score must be a number between 0 and 1")
        staged_path(module, policy)  # every module must sit under a source root
    if not policy.get("tests"):
        raise MutationGateError("mutation policy has no tests")
    return policy


def staged_path(repo_path: str, policy: Dict[str, Any]) -> str:
    """Where a repository file lives in the work directory (``qa-engine/x.py`` -> ``src/x.py``)."""
    roots = sorted(policy.get("source_roots", {}).items(), key=lambda item: -len(item[0]))
    for source, target in roots:
        prefix = source.rstrip("/") + "/"
        if repo_path.startswith(prefix):
            return f"{target.rstrip('/')}/{repo_path[len(prefix) :]}"
    raise MutationGateError(f"{repo_path} is not under a configured source root")


def select_scope(policy: Dict[str, Any], changed: Optional[Iterable[str]]) -> tuple[str, List[str]]:
    """(scope label, modules to mutate). ``changed=None`` means a full run."""
    modules = list(policy["modules"])
    if changed is None:
        return "full", modules
    changed_set = {line.strip() for line in changed if line.strip()}
    # A change to the gate, its policy or a selected test can move any module's
    # score, so it cannot be scoped to the files it touches.
    full_triggers = {".qa/mutation-policy.json", "qa-engine/mutation_gate.py", *policy["tests"]}
    if changed_set & full_triggers:
        return "full", modules
    return "diff", [m for m in modules if m in changed_set]


# --------------------------------------------------------------------------- stage


def tracked_files(repo: Path) -> List[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    return [p for p in out.split("\0") if p]


def render_setup_cfg(policy: Dict[str, Any], modules: List[str], also_copy: List[str]) -> str:
    def block(key: str, values: Iterable[str]) -> str:
        return key + " =\n" + "".join(f"    {v}\n" for v in values)

    parts = [
        "# Generated by qa-engine/mutation_gate.py stage; edit .qa/mutation-policy.json instead.\n",
        "[mutmut]\n",
        "source_paths = src\n",
        block("only_mutate", [staged_path(m, policy) for m in modules]),
        block("also_copy", also_copy),
        block("pytest_add_cli_args_test_selection", policy["tests"]),
        f"mutants_dir = {MUTANTS_DIR}\n",
    ]
    if policy.get("disable_mutation_types"):
        parts.append(block("disable_mutation_types", policy["disable_mutation_types"]))
    return "".join(parts)


def stage(repo: Path, work: Path, policy: Dict[str, Any], changed: Optional[List[str]]) -> Dict[str, Any]:
    if work.exists() and any(work.iterdir()):
        raise MutationGateError(f"work directory {work} is not empty")
    scope, modules = select_scope(policy, changed)
    work.mkdir(parents=True, exist_ok=True)
    scope_doc = {"scope": scope, "modules": modules}
    (work / SCOPE_FILE).write_text(json.dumps(scope_doc, indent=2) + "\n", encoding="utf-8")
    if not modules:
        return scope_doc

    for rel in tracked_files(repo):
        try:
            target = staged_path(rel, policy)
        except MutationGateError:
            target = rel
        source = repo / rel
        if not source.is_file():  # deleted in the working tree, or a submodule
            continue
        destination = work / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

    pytest_ini = work / "pytest.ini"
    if pytest_ini.is_file():
        lines = pytest_ini.read_text(encoding="utf-8").splitlines()
        pythonpath = "pythonpath = " + " ".join(policy.get("pythonpath", ["."]))
        lines = [pythonpath if line.startswith("pythonpath") else line for line in lines]
        pytest_ini.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # mutmut runs the tests inside mutants/, so everything they read must be copied there.
    also_copy = sorted(p.name for p in work.iterdir() if p.name not in RESERVED_TOP_LEVEL)
    (work / "setup.cfg").write_text(render_setup_cfg(policy, modules, also_copy), encoding="utf-8")
    return scope_doc


# --------------------------------------------------------------------------- report


def count_statuses(meta: Dict[str, Any]) -> Counter:
    counts: Counter = Counter()
    for code in meta.get("exit_code_by_key", {}).values():
        if code is None:
            counts["not_checked"] += 1
        else:
            counts[STATUS_BY_EXIT_CODE.get(code, "suspicious")] += 1
    return counts


def score_counts(counts: Dict[str, int]) -> Optional[float]:
    scored = sum(n for status, n in counts.items() if status != "skipped")
    if scored == 0:
        return None
    return sum(counts.get(status, 0) for status in DETECTED) / scored


def evaluate_module(work: Path, module: str, policy: Dict[str, Any]) -> ModuleResult:
    floor = float(policy["modules"][module]["min_score"])
    result = ModuleResult(path=module, min_score=floor)
    meta_path = work / MUTANTS_DIR / (staged_path(module, policy) + ".meta")
    if not meta_path.is_file():
        result.error = f"{module}: no mutmut results ({meta_path.name} missing)"
        return result
    try:
        counts = count_statuses(json.loads(meta_path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        result.error = f"{module}: unreadable mutmut results: {exc}"
        return result
    result.counts = dict(sorted(counts.items()))
    result.score = score_counts(counts)
    if counts.get("not_checked"):
        result.error = f"{module}: {counts['not_checked']} mutants were not checked (run incomplete)"
    elif result.score is None:
        result.error = f"{module}: no mutants generated; remove it from the policy or fix the scope"
    else:
        result.passed = result.score >= floor
    return result


def build_report(work: Path, policy: Dict[str, Any]) -> MutationReport:
    try:
        scope_doc = json.loads((work / SCOPE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MutationGateError(f"cannot read {SCOPE_FILE} in {work}; run stage first: {exc}") from exc
    unknown = [m for m in scope_doc.get("modules", []) if m not in policy["modules"]]
    if unknown:
        raise MutationGateError(f"scope lists modules missing from the policy: {', '.join(unknown)}")

    modules = [evaluate_module(work, m, policy) for m in scope_doc.get("modules", [])]
    errors = [m.error for m in modules if m.error]
    regressions = [
        f"{m.path}: mutation score {m.score:.1%} is below its floor {m.min_score:.1%}"
        for m in modules
        if m.score is not None and not m.error and not m.passed
    ]
    total: Counter = Counter()
    for m in modules:
        total.update(m.counts)
    tolerance = float(policy.get("ratchet_tolerance", 0.0))
    ratchet = [
        m.path for m in modules if m.passed and m.score is not None and ratchet_floor(m.score, tolerance) > m.min_score
    ]
    return MutationReport(
        passed=not errors and not regressions,
        scope=scope_doc.get("scope", "unknown"),
        modules=modules,
        score=score_counts(total),
        regressions=regressions,
        errors=errors,
        ratchet_candidates=ratchet,
        evaluated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def ratchet_floor(score: float, tolerance: float) -> float:
    """Floor to record for a measured score: whole-percent, minus run-to-run noise."""
    return max(0.0, math.floor((score - tolerance) * 100) / 100)


def render_markdown(report: MutationReport) -> str:
    verdict = "PASSED" if report.passed else "FAILED"
    overall = "N/A" if report.score is None else f"{report.score:.1%}"
    lines = [
        f"### Mutation testing: {verdict} ({report.scope} scope, overall {overall})",
        "",
    ]
    if not report.modules:
        lines.append("No critical module changed, so no mutants were run.")
        return "\n".join(lines) + "\n"
    lines += [
        "| Module | Score | Floor | Killed | Survived | No tests | Timeout | Status |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for m in report.modules:
        score = "N/A" if m.score is None else f"{m.score:.1%}"
        status = "error" if m.error else ("pass" if m.passed else "below floor")
        c = m.counts
        lines.append(
            f"| `{m.path}` | {score} | {m.min_score:.0%} | {c.get('killed', 0)} | {c.get('survived', 0)} "
            f"| {c.get('no_tests', 0)} | {c.get('timeout', 0)} | {status} |"
        )
    for problem in report.errors + report.regressions:
        lines.append(f"- {problem}")
    if report.ratchet_candidates:
        lines.append(
            "- Floors can be raised for: "
            + ", ".join(f"`{p}`" for p in report.ratchet_candidates)
            + " (`python qa-engine/mutation_gate.py ratchet --report <report.json>`)."
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- ratchet


def apply_ratchet(policy_path: Path, report_data: Dict[str, Any]) -> List[str]:
    """Raise each module floor to its measured score minus tolerance. Never lowers one."""
    policy = load_policy(policy_path)
    tolerance = float(policy.get("ratchet_tolerance", 0.0))
    raised = []
    for module in report_data.get("modules", []):
        if module.get("error") or module.get("score") is None:
            continue
        settings = policy["modules"].get(module["path"])
        if settings is None:
            continue
        floor = ratchet_floor(float(module["score"]), tolerance)
        if floor > settings["min_score"]:
            raised.append(f"{module['path']}: {settings['min_score']:.2f} -> {floor:.2f}")
            settings["min_score"] = floor
    if raised:
        policy_path.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    return raised


# --------------------------------------------------------------------------- CLI


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mutation testing gate (mutmut)")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    sub = parser.add_subparsers(dest="command", required=True)

    p_stage = sub.add_parser("stage", help="Build the mutmut work directory")
    p_stage.add_argument("--work", type=Path, required=True)
    p_stage.add_argument("--repo", type=Path, default=REPO_ROOT)
    p_stage.add_argument(
        "--changed-files",
        type=Path,
        default=None,
        help="File listing changed paths, one per line; limits the scope (PRs)",
    )

    p_report = sub.add_parser("report", help="Score a finished mutmut run against the floors")
    p_report.add_argument("--work", type=Path, required=True)
    p_report.add_argument("--output-json", type=Path, default=None)
    p_report.add_argument("--output-markdown", type=Path, default=None)

    p_ratchet = sub.add_parser("ratchet", help="Raise floors from a report")
    p_ratchet.add_argument("--report", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy)
        if args.command == "stage":
            changed = None
            if args.changed_files is not None:
                changed = args.changed_files.read_text(encoding="utf-8").splitlines()
            scope = stage(args.repo.resolve(), args.work.resolve(), policy, changed)
            print(json.dumps(scope))
            return 0
        if args.command == "report":
            report = build_report(args.work.resolve(), policy)
            markdown = render_markdown(report)
            for path, text in (
                (args.output_json, json.dumps(report.to_dict(), indent=2) + "\n"),
                (args.output_markdown, markdown),
            ):
                if path is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")
            print(markdown)
            return 0 if report.passed else 1
        raised = apply_ratchet(args.policy, json.loads(args.report.read_text(encoding="utf-8")))
        print("\n".join(raised) if raised else "No floor raised.")
        return 0
    except (MutationGateError, OSError, json.JSONDecodeError, subprocess.CalledProcessError) as exc:
        print(f"mutation gate error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
