"""Bounded test history from retained evidence files, never guessed results."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core import evidence_explorer as ee

_REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub"
_SHA = re.compile(r"[0-9a-f]{40}")
_RUN_URL = re.compile(re.escape(_REPO) + r"/actions/runs/[0-9]+(?:/attempts/[0-9]+)?")
_MAX_FILES = 52
_MAX_LEGACY_FILES = 10
_WINDOWS = (10, 20, 30, 50)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MAX_TEXT = 200
# Where a layer's CI job uploads its reports and traces (see .github/workflows/ci.yml).
_ARTIFACTS = {"pytest": "ci-evidence-backend", "vitest": "ci-evidence-vitest", "playwright": "ci-evidence-e2e"}


def _signature() -> tuple:
    evidence_root = ee._REPO_ROOT / ".qa" / "evidence"
    history_root = ee._REPO_ROOT / ".qa" / "test-history"
    latest = evidence_root / "latest_evidence.json"
    evidence_files = ee._evidence_files(evidence_root, "RUN-*")
    if latest.is_file():
        evidence_files.append(latest)

    def entries(files: list[Path], full: bool) -> list[tuple]:
        stats = []
        for path in set(files):
            try:
                stat = path.stat()
            except OSError:
                continue
            stats.append((str(path), stat.st_mtime_ns, stat.st_size, full))
        stats.sort(key=lambda entry: (entry[1], entry[0]), reverse=True)
        return stats

    full = entries(evidence_files, True)
    compact = entries(ee._evidence_files(history_root, "RUN-*"), False)
    selected_full = full[:_MAX_LEGACY_FILES]
    if len(full) > _MAX_LEGACY_FILES and latest.is_file() and not any(row[0] == str(latest) for row in selected_full):
        selected_full[-1] = next(row for row in full if row[0] == str(latest))
    # Prefer the full canonical snapshot when both archives hold the same run.
    return (
        len(full) <= _MAX_LEGACY_FILES and len(compact) <= _MAX_FILES,
        tuple(selected_full + compact[:_MAX_FILES]),
    )


def _attempts(rec: dict) -> list[dict] | None:
    attempts = rec.get("attempts")
    if not isinstance(attempts, list):
        return None
    rows = []
    for attempt in attempts:
        if not isinstance(attempt, dict):
            return None
        retry, status, duration = attempt.get("retry"), attempt.get("status"), attempt.get("duration_ms")
        if type(retry) is not int or retry < 0 or not isinstance(status, str) or not status:
            return None
        if duration is not None and (type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
            return None
        rows.append({"retry": retry, "status": status, "duration_ms": duration})
    return rows


def _text(value: object) -> str | None:
    """A short recorded string. Control characters are removed; nothing is invented."""
    if not isinstance(value, str) or not value.strip():
        return None
    return _CONTROL.sub(" ", value).strip()[:_MAX_TEXT]


def _recorded_result(rec: dict) -> dict | None:
    """Expected and actual as stored for this run, plus the first paired assertion when one exists."""
    result: dict = {"expected": _text(rec.get("expected")), "actual": _text(rec.get("actual"))}
    for item in rec.get("proof_items") or []:
        if (
            isinstance(item, dict)
            and item.get("kind") == "assertion"
            and _text(item.get("expected"))
            and _text(item.get("actual"))
        ):
            line = item.get("line")
            result["assertion"] = {
                "path": _text(item.get("path")),
                "line": line if type(line) is int and line > 0 else None,
                "expected": _text(item["expected"]),
                "actual": _text(item["actual"]),
            }
            break
    result.setdefault("assertion", None)
    return result if any(result.values()) else None


@lru_cache(maxsize=2)
def _changes_cached(path: str, mtime_ns: int, size: int) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pairs = data.get("pairs") if isinstance(data, dict) and data.get("schema") == 1 else None
    return pairs if isinstance(pairs, dict) else {}


def _changes(older: str | None, newer: str | None) -> dict | None:
    """Commits and files between two exact revisions, from .qa/run-changes.json; None when not recorded."""
    if not (isinstance(older, str) and isinstance(newer, str) and _SHA.fullmatch(older) and _SHA.fullmatch(newer)):
        return None
    path = ee._REPO_ROOT / ".qa" / "run-changes.json"
    try:
        stat = path.stat()
    except OSError:
        return None
    entry = _changes_cached(str(path), stat.st_mtime_ns, stat.st_size).get(f"{older}..{newer}")
    return entry if isinstance(entry, dict) else None


def _test_file_candidates(test_id: str | None) -> list[tuple[str, bool]]:
    """(path or file name, exact) candidates for the test's own source file, read from its stable ID.

    A pytest class-based ID carries "module.Class", so every dotted prefix is a candidate module.
    """
    if not test_id:
        return []
    layer, _, rest = test_id.partition("::")
    target = rest.split("::", 1)[0]
    if layer == "pytest" and re.fullmatch(r"[A-Za-z0-9_.]+", target):
        parts = target.split(".")
        return [("/".join(parts[:n]) + ".py", True) for n in range(len(parts), 0, -1)]
    if layer in {"playwright", "vitest"} and target:
        name = re.sub(r":[0-9]+$", "", target).rsplit("/", 1)[-1]
        # A redacted identity ("redacted-id-<hash>") names no file: it must not be read as one.
        if re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:spec|test)\.[cm]?[jt]sx?", name):
            return [(name, False)]
    return []


def _test_file_changed(changes: dict, test_ids: list[str | None]) -> bool | None:
    files = changes.get("changed_files")
    if not isinstance(files, list):
        return None
    resolved = [_test_file_candidates(test_id) for test_id in test_ids]
    candidates = [c for group in resolved for c in group]
    if not candidates:
        return None
    for name, exact in candidates:
        if any(isinstance(f, str) and (f == name if exact else f == name or f.endswith("/" + name)) for f in files):
            return True
    # A truncated list, or an id that names no file, cannot prove the file is unchanged.
    return None if changes.get("files_truncated") or not all(resolved) else False


def _explain(older: dict, newer: dict, older_result: dict | None, newer_result: dict | None) -> dict:
    src, dst = older["commit_sha"], newer["commit_sha"]
    same_revision = isinstance(src, str) and src == dst
    changes = None if same_revision else _changes(src, dst)
    test_file = _test_file_changed(changes, [older["test_id"], newer["test_id"]]) if changes else None
    if same_revision:
        cause = "Same revision in both runs. Likely a flaky test or the environment; not proven."
    elif changes and test_file is True:
        cause = "Likely cause: the test's own file changed between these revisions. Not proven."
    elif changes and test_file is False:
        cause = "Likely cause: other code changed between these revisions; the test file did not. Not proven."
    elif changes:
        cause = "Code changed between these revisions; whether the test file changed is not recorded."
    else:
        cause = "Cause not recorded: the changes between these revisions are not stored."
    return {
        "likely_cause": cause,
        "same_revision": same_revision,
        "test_file_changed": test_file,
        "commit_count": changes.get("commit_count") if changes else None,
        "commits": [
            {"sha": c["sha"], "subject": c["subject"], "pr": c.get("pr")}
            for c in (changes or {}).get("commits", [])
            if isinstance(c, dict) and isinstance(c.get("sha"), str) and isinstance(c.get("subject"), str)
        ],
        "failed_run": {"run_id": older["run_id"], "failure_reason": older["failure_reason"], "result": older_result},
        "passed_run": {"run_id": newer["run_id"], "failure_reason": None, "result": newer_result},
    }


def _trusted_compact_identity(data: dict, filename: str) -> bool:
    """A compact row must be bound to an actual run, attempt and exact revision."""
    source = data.get("source")
    if not isinstance(source, dict):
        return False
    revision = data.get("commit_sha")
    native_id = source.get("workflow_run_id")
    attempt = source.get("run_attempt")
    if (
        not isinstance(revision, str)
        or not _SHA.fullmatch(revision)
        or revision != source.get("tested_revision")
        or type(native_id) is not int
        or native_id < 1
        or type(attempt) is not int
        or attempt < 1
    ):
        return False
    identity = f"RUN-CI-{native_id}-{revision[:8].upper()}" + (f"-A{attempt}" if attempt > 1 else "")
    return (
        data.get("run_id") == identity
        and ee._run_id_from_path(Path(filename)) == identity
        and source.get("workflow_run_url") == f"{_REPO}/actions/runs/{native_id}/attempts/{attempt}"
    )


@lru_cache(maxsize=1)
def _index(signature: tuple) -> tuple:
    selection_complete, entries = signature
    runs: dict[str, tuple] = {}
    unreadable = 0
    for filename, _, _, full in entries:
        data = ee._load_evidence_file(Path(filename))
        if not data or (not full and not _trusted_compact_identity(data, filename)):
            unreadable += 1
            continue
        run_id = data.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            unreadable += 1
            continue
        if run_id in runs:
            if runs[run_id][1] != data.get("commit_sha"):
                unreadable += 1
            continue
        source = data.get("source") or {}
        revision = data.get("commit_sha")
        run_url = source.get("workflow_run_url")
        if not isinstance(run_url, str) or not _RUN_URL.fullmatch(run_url):
            run_url = None
        attempt = source.get("run_attempt")
        if type(attempt) is not int or attempt < 1:
            attempt = None
        seen: dict[str, list[dict]] = defaultdict(list)
        for rec in data.get("records", []):
            test_id = rec.get("stable_test_id") or rec.get("test_id")
            if isinstance(test_id, str) and test_id:
                seen[test_id].append(rec)
        rows = {}
        for test_id, records in seen.items():
            if len(records) != 1:
                # A collision is not an authoritative match.
                continue
            rec = records[0]
            evidence_gap = rec.get("evidence_gap") is True
            failure_reason = None
            if evidence_gap:
                failure_reason = "Required runner evidence unavailable; product failure not established."
            elif rec.get("failure_reason"):
                failure_reason = "Failure recorded; inspect original CI evidence."
            rows[test_id] = (
                rec.get("test_id"),
                rec.get("status") or "UNKNOWN",
                _attempts(rec),
                failure_reason,
                rec.get("flaky") is True and not evidence_gap,
                evidence_gap,
                _recorded_result(rec),
            )
        runs[run_id] = (data.get("timestamp") or "", revision, run_url, attempt, full, rows)
    ordered = sorted(runs.items(), key=lambda item: (item[1][0], item[0]), reverse=True)
    return ordered, selection_complete, unreadable


def _trace(run_url: str | None, test_id: str | None) -> dict | None:
    """Where this test's reports and traces live. GitHub keeps artifacts for a limited time, and no per-test link is stored."""
    layer = (test_id or "").partition("::")[0]
    artifact = _ARTIFACTS.get(layer)
    if not run_url or not artifact:
        return None
    return {"run_url": run_url, "artifact_name": artifact, "per_test_link": False}


def _summary(items: list[dict]) -> dict[str, int]:
    counts = {
        "passed": 0,
        "failed": 0,
        "flaky": 0,
        "retried": 0,
        "evidence_gap": 0,
        "not_recorded": 0,
        "other": 0,
        "fail_to_pass": 0,
    }
    for item in items:
        status = item["status"]
        if item["evidence_gap"]:
            counts["evidence_gap"] += 1
        elif status == "NOT_RECORDED":
            counts["not_recorded"] += 1
        elif status == "PASS":
            counts["passed"] += 1
        elif status == "FAIL":
            counts["failed"] += 1
        elif status != "FLAKY":
            counts["other"] += 1
        if not item["evidence_gap"] and (status == "FLAKY" or item["flaky"]):
            counts["flaky"] += 1
        if len(item["attempts"] or []) > 1:
            counts["retried"] += 1
        if item["transition_from_run_id"]:
            counts["fail_to_pass"] += 1
    return counts


_TREND_RUNS = 10
_TREND_LABELS = {
    "UP": "All recorded runs passed",
    "RIGHT": "Mixed results across recorded runs",
    "DOWN": "All recorded runs failed",
}


def get_trends(test_ids: list[str]) -> dict[str, dict | None]:
    """Direction over each test's own newest ten recorded runs, for many tests at once, from the cached index.

    Runs that do not hold the test, skipped runs, flaky runs and evidence gaps are never counted as passes.
    No pass or fail recorded means no arrow (None).
    """
    runs, _, _ = _index(_signature())
    all_rows = [rows for _, (_, _, _, _, _, rows) in runs]
    trends: dict[str, dict | None] = {}
    for test_id in set(test_ids):
        counts = {"passed": 0, "failed": 0, "other": 0}
        for rows in all_rows:
            if sum(counts.values()) >= _TREND_RUNS:
                break
            row = rows.get(test_id)
            if row is None:
                continue
            status, flaky, evidence_gap = row[1], row[4], row[5]
            if evidence_gap or flaky:
                counts["other"] += 1
            elif status == "PASS":
                counts["passed"] += 1
            elif status == "FAIL":
                counts["failed"] += 1
            else:
                counts["other"] += 1
        recorded = sum(counts.values())
        if not counts["passed"] and not counts["failed"]:
            trends[test_id] = None
            continue
        if counts["passed"] == recorded:
            direction = "UP"
        elif counts["failed"] == recorded:
            direction = "DOWN"
        else:
            direction = "RIGHT"
        trends[test_id] = {
            "direction": direction,
            "label": f"{_TREND_LABELS[direction]}: {counts['passed']} passed, {counts['failed']} failed, {counts['other']} other of {recorded} recorded",
            "runs_recorded": recorded,
            "runs_requested": _TREND_RUNS,
            **counts,
        }
    return trends


def get_test_history(test_id: str, limit: int = 10) -> dict[str, Any]:
    """One exact test ID across retained runs, with an explicit gap for absent evidence."""
    if limit not in _WINDOWS:
        raise ValueError("Invalid history window")
    runs, selection_complete, unreadable = _index(_signature())
    items = []
    matched = 0
    for run_id, (timestamp, sha, run_url, run_attempt, full, rows) in runs[:limit]:
        row = rows.get(test_id)
        if row is None:
            row = (None, "NOT_RECORDED", None, None, False, False, None)
        else:
            matched += 1
        original_id, status, attempts, failure_reason, flaky, evidence_gap, result = row
        items.append(
            {
                "run_id": run_id,
                "timestamp": timestamp,
                "commit_sha": sha,
                "run_url": run_url,
                "run_attempt": run_attempt,
                "detail_available": full and original_id is not None,
                "flaky": flaky,
                "evidence_gap": evidence_gap,
                "test_id": original_id,
                "status": status,
                "attempts": attempts,
                "failure_reason": failure_reason,
                "transition_from_run_id": None,
                "compare_url": None,
                "explanation": None,
                "trace": _trace(run_url, original_id),
                "recorded_result": result,
            }
        )
    for newer, older in zip(items, items[1:]):
        src, dst = older["commit_sha"], newer["commit_sha"]
        if (
            newer["status"] == "PASS"
            and older["status"] == "FAIL"
            and not older["evidence_gap"]
            and not newer["evidence_gap"]
        ):
            newer["transition_from_run_id"] = older["run_id"]
            newer["explanation"] = _explain(older, newer, older["recorded_result"], newer["recorded_result"])
            # Exact code comparison is not a claim of causal repair.
            if (
                src != dst
                and isinstance(src, str)
                and isinstance(dst, str)
                and _SHA.fullmatch(src)
                and _SHA.fullmatch(dst)
            ):
                newer["compare_url"] = f"{_REPO}/compare/{src}...{dst}"
    return {
        "test_id": test_id,
        "requested_runs": limit,
        "retained_runs": len(runs),
        "matched_runs": matched,
        "scanned_runs": len(items),
        "unreadable_files": unreadable,
        "selection_complete": selection_complete,
        # Retained evidence is not a complete list of all CI runs.
        "history_complete": False,
        "summary": _summary(items),
        "items": items,
    }
