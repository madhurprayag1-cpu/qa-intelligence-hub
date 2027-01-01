"""Opt-in real pytest event evidence; raw runtime values and logs are not published."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sys
from pathlib import Path

import pytest
from _pytest.junitxml import mangle_test_address

from http_status_evidence import status_comparison
from pytest_scalar_evidence import marked_assertion, scalar_comparison


def pytest_addoption(parser):
    parser.addoption("--case-evidence", default=None, help="Write per-case pytest event JSONL")


def pytest_configure(config):
    path = config.getoption("case_evidence")
    if path:
        if not config.getini("enable_assertion_pass_hook"):
            raise pytest.UsageError("case evidence requires -o enable_assertion_pass_hook=true")
        config.pluginmanager.register(CaseEvidence(Path(path), Path(config.rootpath)), "qa-case-evidence")


class CaseEvidence:
    def __init__(self, path: Path, root: Path):
        self.root = root.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open("x", encoding="utf-8")
        self.key = os.urandom(32)
        self.sequence = 0
        self.assertions = {}
        self.events = 0

    def _emit(self, data):
        self.sequence += 1
        self.stream.write(
            json.dumps(
                {"schema_version": 1, "sequence": self.sequence, **data},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        )

    def _opaque(self, value):
        raw = value.encode("utf-8", errors="replace")
        return {"bytes": len(raw), "opaque_hmac_sha256": hmac.new(self.key, raw, hashlib.sha256).hexdigest()}

    def _relative(self, filename):
        try:
            candidate = Path(filename)
            candidate = self.root / candidate if not candidate.is_absolute() else candidate
            return candidate.resolve().relative_to(self.root).as_posix()
        except (ValueError, OSError):
            return None

    @staticmethod
    def _native_compare_only(item):
        hooks = item.ihook.pytest_assertrepr_compare.get_hookimpls()
        return bool(hooks) and all(h.function.__module__ == "_pytest.assertion" for h in hooks)

    def pytest_assertion_pass(self, item, lineno, orig, expl):
        frame = sys._getframe(1)
        source = None
        while frame is not None:
            path = self._relative(frame.f_code.co_filename)
            if path and frame.f_lineno == lineno and not path.startswith(".venv/"):
                source = {"path": path, "line": lineno}
                break
            frame = frame.f_back
        self.assertions[item.nodeid] = self.assertions.get(item.nodeid, 0) + 1
        self._emit(
            {
                "event": "assertion_pass",
                "nodeid": item.nodeid,
                "source": source,
                "assertion_line": lineno,
                "expression": self._opaque(orig),
                "evaluated_explanation": self._opaque(expl),
            }
        )

        marked = marked_assertion(self.root, source, orig=orig) or marked_assertion(self.root, source)
        if not self._native_compare_only(item):
            if marked:
                self.unavailable_comparison(item, source)
            return
        comparison = status_comparison(
            self.root,
            source,
            self._relative(item.path),
            native_explanation=expl,
            passed=True,
            orig=orig,
        )
        if comparison:
            self._emit({"event": "http_status_comparison", "nodeid": item.nodeid, **comparison})
        scalar = scalar_comparison(
            self.root,
            source,
            self._relative(item.path),
            frame_locals=frame.f_locals if frame is not None else {},
            native_explanation=expl,
            passed=True,
            orig=orig,
        )
        if scalar:
            self.synthetic_comparison(item, **scalar)
        elif marked:
            self.unavailable_comparison(item, source)

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        if report.when == "call" and report.failed and not hasattr(report, "wasxfail"):
            crash = getattr(report.longrepr, "reprcrash", None)
            if crash and call.excinfo is not None and call.excinfo.type is AssertionError:
                # Check the actual failure traceback location as well as the
                # native reprcrash. Do not parse the full report text.
                entry = call.excinfo.traceback[-1]
                source_path = self._relative(crash.path)
                if source_path == self._relative(entry.path) and crash.lineno == entry.lineno + 1:
                    marked_source = {"path": source_path, "line": crash.lineno}
                    marked = marked_assertion(self.root, marked_source)
                    if not self._native_compare_only(item) or not crash.message.startswith("assert "):
                        if marked:
                            self.unavailable_comparison(item, marked_source)
                        return report
                    comparison = status_comparison(
                        self.root,
                        {"path": source_path, "line": crash.lineno},
                        self._relative(item.path),
                        native_explanation=crash.message[len("assert ") :],
                        passed=False,
                    )
                    if comparison:
                        self._emit({"event": "http_status_comparison", "nodeid": item.nodeid, **comparison})
                    scalar = scalar_comparison(
                        self.root,
                        {"path": source_path, "line": crash.lineno},
                        self._relative(item.path),
                        frame_locals=entry.frame.f_locals,
                        native_explanation=crash.message[len("assert ") :],
                        passed=False,
                    )
                    if scalar:
                        self.synthetic_comparison(item, **scalar)
                    elif marked:
                        self.unavailable_comparison(item, marked_source)
        return report

    def unavailable_comparison(self, item, source):
        self._emit(
            {"event": "synthetic_comparison", "nodeid": item.nodeid, "source": source, "comparison": "unavailable"}
        )

    def synthetic_comparison(self, item, *, actual, expected, passed, source):
        self._emit(
            {
                "event": "synthetic_comparison",
                "nodeid": item.nodeid,
                "source": source,
                "expected": expected,
                "actual": actual,
                "comparison": "typed_equality",
                "passed": passed,
            }
        )

    def pytest_runtest_logreport(self, report):
        self.events += 1
        path, line0, _ = report.location
        seconds = report.duration
        if not math.isfinite(seconds) or seconds < 0:
            raise pytest.UsageError("invalid execution report duration")
        names = mangle_test_address(report.nodeid)
        evidence = {
            "event": "subtest" if hasattr(report, "context") else "stage",
            "nodeid": report.nodeid,
            "junit_identity": [".".join(names[:-1]), names[-1]],
            "stage": report.when,
            "outcome": report.outcome,
            "duration_seconds": seconds,
            "source": {"path": self._relative(path), "line": line0 + 1 if type(line0) is int else None},
            "assertion_pass_events_since_previous_stage": self.assertions.pop(report.nodeid, 0),
            "captured": {
                "stdout": self._opaque(report.capstdout),
                "stderr": self._opaque(report.capstderr),
                "log": self._opaque(report.caplog),
            },
        }
        crash = getattr(report.longrepr, "reprcrash", None)
        if report.failed:
            evidence["failure"] = {
                "diagnostic": self._opaque(report.longreprtext),
                "source": {"path": self._relative(crash.path), "line": crash.lineno} if crash else None,
            }
        if hasattr(report, "wasxfail"):
            evidence["expected_failure"] = True
        self._emit(evidence)

    def pytest_sessionfinish(self, session, exitstatus):
        self._emit({"event": "session_finish", "exitstatus": int(exitstatus), "stage_reports": self.events})
        self.stream.flush()

    def pytest_unconfigure(self, config):
        self.stream.close()
