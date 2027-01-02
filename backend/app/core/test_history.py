"""Bounded test history from retained evidence files, never guessed results."""

from __future__ import annotations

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
            )
        runs[run_id] = (data.get("timestamp") or "", revision, run_url, attempt, full, rows)
    ordered = sorted(runs.items(), key=lambda item: (item[1][0], item[0]), reverse=True)
    return ordered, selection_complete, unreadable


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
            row = (None, "NOT_RECORDED", None, None, False, False)
        else:
            matched += 1
        original_id, status, attempts, failure_reason, flaky, evidence_gap = row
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
