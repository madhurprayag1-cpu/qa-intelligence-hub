"""Unit tests for qa-engine/failure_triage.py (CI failure clustering and triage)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
import failure_triage as ft  # noqa: E402

RUN_URL = "https://github.com/example/repo/actions/runs/123"

# Two API tests fail on the same product bug at different assertion lines,
# with different booking ids in the message: they must form one cluster.
PRODUCT_TB = """tests/api/test_booking.py:{line}: in test_{name}
    resp = client.post("/bookings")
backend/app/services/pricing.py:88: in total
    raise ValueError(f"negative fare for booking {booking}")
E   ValueError: negative fare for booking {booking}
backend/app/services/pricing.py:88: ValueError"""

JUNIT = f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.api.test_booking" name="test_create" time="0.1">
    <failure message="ValueError: negative fare for booking 482913">{PRODUCT_TB.format(line=10, name="create", booking=482913)}</failure></testcase>
  <testcase classname="tests.api.test_booking" name="test_refund" time="0.1">
    <failure message="ValueError: negative fare for booking 773311">{PRODUCT_TB.format(line=40, name="refund", booking=773311)}</failure></testcase>
  <testcase classname="tests.database.test_orders" name="test_insert" time="0.1">
    <error message="sqlalchemy.exc.IntegrityError: (psycopg.errors.UniqueViolation) duplicate key value violates unique constraint &quot;orders_pkey&quot;">trace</error></testcase>
  <testcase classname="tests.api.test_health" name="test_db" time="0.1">
    <failure message="sqlalchemy.exc.OperationalError: connection to server at &quot;localhost&quot;, port 5432 failed: Connection refused">trace</failure></testcase>
  <testcase classname="tests.api.test_ok" name="test_ok" time="0.1"/>
  <testcase classname="tests.api.test_skip" name="test_skip" time="0"><skipped message="later"/></testcase>
</testsuite></testsuites>
"""


def _pw_test(status, message, stack="", attachments=None, retries=0):
    results = [
        {"status": "failed", "error": {"message": message, "stack": stack}, "attachments": attachments or []}
        for _ in range(retries + 1)
    ]
    if status == "flaky":
        results[-1] = {"status": "passed"}
    return {"status": status, "projectName": "chromium", "results": results}


PLAYWRIGHT = {
    "suites": [
        {
            "title": "booking.spec.ts",
            "file": "booking.spec.ts",
            "specs": [
                {
                    "title": "TC-1 pays",
                    "file": "booking.spec.ts",
                    "tests": [
                        _pw_test(
                            "unexpected",
                            "\x1b[31mError: strict mode violation: getByRole('button') resolved to 3 elements\x1b[39m",
                            "Error: strict mode violation\n    at PayPage.pay (/home/runner/work/r/r/tests/ui/pages/pay.page.ts:12:5)",
                            [
                                {
                                    "name": "trace",
                                    "contentType": "application/zip",
                                    "path": "/home/runner/work/r/r/test-results/browser-artifacts/booking-TC-1-retry1/trace.zip",
                                },
                                {
                                    "name": "screenshot",
                                    "contentType": "image/png",
                                    "path": "/home/runner/work/r/r/test-results/browser-artifacts/booking-TC-1/test-failed-1.png",
                                },
                            ],
                            retries=2,
                        )
                    ],
                },
                {
                    "title": "TC-2 flaky but passed",
                    "file": "booking.spec.ts",
                    "tests": [_pw_test("flaky", "x", retries=1)],
                },
                {"title": "TC-3 passes", "file": "booking.spec.ts", "tests": [{"status": "expected", "results": [{}]}]},
            ],
            "suites": [
                {
                    "title": "refunds",
                    "specs": [
                        {
                            "title": "TC-4 total",
                            "file": "booking.spec.ts",
                            "tests": [
                                _pw_test(
                                    "unexpected",
                                    'Error: expect(locator).toHaveText(expected)\n\nExpected: "$120.00"\nReceived: "$0.00"',
                                    "    at /home/runner/work/r/r/tests/ui/booking.spec.ts:40:7",
                                )
                            ],
                        },
                    ],
                }
            ],
        }
    ]
}


@pytest.fixture()
def reports(tmp_path):
    junit = tmp_path / "pytest-report.xml"
    junit.write_text(JUNIT, encoding="utf-8")
    pw = tmp_path / "playwright-report.json"
    pw.write_text(json.dumps(PLAYWRIGHT), encoding="utf-8")
    return junit, pw


def _report(reports, flaky_ids=()):
    failures, warnings = ft.collect(*reports)
    return ft.build_report(failures, revision="a" * 40, run_url=RUN_URL, flaky_ids=flaky_ids, warnings=warnings)


def _cluster_for(report, test_fragment):
    return next(c for c in report["clusters"] if any(test_fragment in t for t in c["tests"]))


# --- parsing -------------------------------------------------------------- #
def test_only_failed_tests_are_collected(reports):
    failures, warnings = ft.collect(*reports)
    ids = {f.test_id for f in failures}
    assert warnings == []
    assert len(failures) == 6
    assert "pytest::tests.api.test_ok::test_ok" not in ids
    assert not any("flaky but passed" in i or "TC-3" in i for i in ids)


def test_playwright_ids_match_flaky_history_format(reports):
    failures, _ = ft.collect(None, reports[1])
    ids = sorted(f.test_id for f in failures)
    assert ids == [
        "playwright::booking.spec.ts::[chromium] > TC-1 pays",
        "playwright::booking.spec.ts::[chromium] > refunds > TC-4 total",
    ]


def test_ansi_codes_are_stripped_and_retries_counted(reports):
    failure = next(f for f in ft.collect(None, reports[1])[0] if "TC-1" in f.test_id)
    assert "\x1b" not in failure.message
    assert failure.retries == 2


def test_trace_paths_are_relative_to_the_artifact(reports):
    failure = next(f for f in ft.collect(None, reports[1])[0] if "TC-1" in f.test_id)
    assert {"name": "trace", "path": "browser-artifacts/booking-TC-1-retry1/trace.zip"} in failure.attachments


# --- signatures ----------------------------------------------------------- #
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("negative fare for booking 482913", "negative fare for booking <N>"),
        ("assert 500 == 200", "assert 500 == 200"),  # status codes keep meaning
        ("id 3f2b8c1e-1111-4a4a-9b9b-0123456789ab missing", "id <UUID> missing"),
        ("at 2026-12-13T03:20:00.123Z", "at <TS>"),
        ("Timeout 30000ms exceeded", "Timeout 30000ms exceeded"),
        ("Timeout 30000 ms exceeded", "Timeout <N> ms exceeded"),
        ("obj at 0x7f3a2b  here", "obj at <ADDR> here"),
        ("first line\nsecond line", "first line"),
    ],
)
def test_normalize_message_removes_volatile_values(raw, expected):
    assert ft.normalize_message(raw) == expected


def test_same_product_bug_in_different_tests_clusters_once(reports):
    cluster = _cluster_for(_report(reports), "test_create")
    assert cluster["count"] == 2
    assert cluster["origin_frame"] == "backend/app/services/pricing.py"
    assert cluster["category"] == "product"
    assert cluster["rule"] == "raised-in-product-code"
    assert "backend/app/services/pricing.py" in cluster["signature"]


def test_test_code_frames_are_not_part_of_the_signature():
    a = ft.Failure("t1", "pytest", "assert 500 == 200", "tests/api/test_a.py:10: AssertionError")
    b = ft.Failure("t2", "pytest", "assert 500 == 200", "tests/api/test_b.py:99: AssertionError")
    assert ft.signature(a) == ft.signature(b)


def test_library_frames_are_ignored():
    f = ft.Failure("t", "pytest", "KeyError: 'x'", "/usr/lib/python3.13/site-packages/x/y.py:3: KeyError")
    assert ft.origin_frame(f) is None


# --- classification ------------------------------------------------------- #
@pytest.mark.parametrize(
    "message, category, rule",
    [
        ("connect ECONNREFUSED 127.0.0.1:8000", "environment", "service-unreachable"),
        ("page.goto: net::ERR_CONNECTION_REFUSED at http://localhost:5173/", "environment", "service-unreachable"),
        (
            "browserType.launch: Executable doesn't exist at /ms-playwright/chromium",
            "environment",
            "dependency-unavailable",
        ),
        ("psycopg.errors.UniqueViolation: duplicate key value", "data", "data-constraint"),
        ("sqlalchemy.exc.NoResultFound: No row was found", "data", "data-missing"),
        ("psycopg.errors.DeadlockDetected: deadlock detected", "timing", "race-or-lock"),
        ("Error: strict mode violation: resolved to 2 elements", "automation", "locator-ambiguous"),
        ("fixture 'admin_token' not found", "automation", "test-code-error"),
        ("ModuleNotFoundError: No module named 'foo'", "automation", "test-code-error"),
        ("locator.click: Timeout 30000ms exceeded.\nwaiting for getByRole('button')", "automation", "locator-timeout"),
        ("Test timeout of 30000ms exceeded.", "timing", "test-timeout"),
        ("assert 500 == 200", "product", "server-error"),
        ("assert 'PENDING' == 'CONFIRMED'", "product", "assertion-mismatch"),
        ("Something odd happened", "inconclusive", "no-rule-matched"),
    ],
)
def test_classification_rules(message, category, rule):
    verdict = ft.classify(ft.Failure("t", "pytest", message))
    assert (verdict.category, verdict.rule) == (category, rule)


def test_every_rule_uses_a_documented_category():
    assert {r.category for r in ft.RULES} <= set(ft.CATEGORIES)


def test_report_categories_for_fixture_run(reports):
    report = _report(reports)
    assert report["failed_tests"] == 6
    assert _cluster_for(report, "test_insert")["category"] == "data"
    assert _cluster_for(report, "test_db")["category"] == "environment"
    assert _cluster_for(report, "TC-1")["category"] == "automation"
    assert _cluster_for(report, "TC-4")["category"] == "product"
    assert report["by_category"] == {"product": 3, "automation": 1, "data": 1, "environment": 1}
    assert report["clusters"][0]["count"] == 2  # largest cluster first


def test_test_flaky_on_this_revision_is_downgraded_to_timing(reports):
    tc4 = "playwright::booking.spec.ts::[chromium] > refunds > TC-4 total"
    failures, warnings = ft.collect(*reports)
    report = ft.build_report(failures, flaky_ids=[tc4], flaky_now_ids=[tc4], warnings=warnings)
    cluster = _cluster_for(report, "TC-4")
    assert cluster["category"] == "timing"
    assert cluster["confidence"] == "low"
    assert cluster["flaky_this_revision"] == [tc4]


def test_flaky_history_from_other_revisions_marks_but_does_not_downgrade(reports):
    """Older flakes must not mask a real regression on a new revision."""
    tc4 = "playwright::booking.spec.ts::[chromium] > refunds > TC-4 total"
    cluster = _cluster_for(_report(reports, flaky_ids=[tc4]), "TC-4")
    assert cluster["category"] == "product"
    assert cluster["known_flaky_tests"] == [tc4]
    assert cluster["flaky_this_revision"] == []


def test_flaky_on_revision_reads_flipped_revisions(tmp_path):
    path = tmp_path / "flaky-report.json"
    path.write_text(
        json.dumps(
            {
                "flaky_tests": [
                    {"test_id": "a", "flipped_revisions": ["r1"]},
                    {"test_id": "b", "flipped_revisions": ["r2"]},
                    {"test_id": "c", "retry_flakes": 1},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert ft.load_flaky_on_revision(path, "r1") == ["a"]
    assert ft.load_flaky_on_revision(path, "") == []


def test_cluster_ids_are_stable_between_runs(reports):
    assert [c["id"] for c in _report(reports)["clusters"]] == [c["id"] for c in _report(reports)["clusters"]]


def test_request_ids_are_linked():
    f = ft.Failure("t", "pytest", "assert 500 == 200", "response headers: {'x-request-id': 'req-8f2a91c0d4'}")
    assert ft.request_ids(f) == ["req-8f2a91c0d4"]


# --- markdown and CLI ----------------------------------------------------- #
def test_markdown_links_trace_and_run(reports):
    md = ft.report_markdown(_report(reports))
    assert "### CI failure triage" in md
    assert "**6** failed test(s) in **5** cluster(s)" in md
    assert "browser-artifacts/booking-TC-1-retry1/trace.zip" in md
    assert "ci-evidence-e2e" in md
    assert RUN_URL in md
    assert "not root causes" in md


def test_markdown_escapes_pipes():
    f = ft.Failure("t|x", "pytest", "assert 'a|b' == 'c'")
    md = ft.report_markdown(ft.build_report([f]))
    assert "a\\|b" in md


def test_markdown_for_green_run():
    assert "No failed tests" in ft.report_markdown(ft.build_report([]))


def test_cli_writes_outputs_and_exits_zero(reports, tmp_path):
    md, js = tmp_path / "out" / "triage.md", tmp_path / "out" / "triage.json"
    code = ft.main(
        [
            "--junit-xml",
            str(reports[0]),
            "--playwright-json",
            str(reports[1]),
            "--run-url",
            RUN_URL,
            "--output-markdown",
            str(md),
            "--output-json",
            str(js),
        ]
    )
    assert code == 0
    assert json.loads(js.read_text())["failed_tests"] == 6
    assert "CI failure triage" in md.read_text()


def test_cli_never_fails_on_missing_or_corrupt_reports(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    flaky = tmp_path / "flaky.json"
    flaky.write_text("[oops", encoding="utf-8")
    js = tmp_path / "triage.json"
    code = ft.main(
        [
            "--junit-xml",
            str(tmp_path / "missing.xml"),
            "--playwright-json",
            str(bad),
            "--flaky-json",
            str(flaky),
            "--output-json",
            str(js),
        ]
    )
    report = json.loads(js.read_text())
    assert code == 0
    assert len(report["warnings"]) == 3
    assert report["failed_tests"] == 0


def test_flaky_report_json_is_read(tmp_path):
    path = tmp_path / "flaky-report.json"
    path.write_text(json.dumps({"flaky_tests": [{"test_id": "a"}, {"test_id": "b"}]}), encoding="utf-8")
    assert ft.load_flaky_ids(path) == ["a", "b"]
    assert ft.load_flaky_ids(tmp_path / "none.json") == []


def test_ci_pipeline_flaky_report_marks_triage_cluster(tmp_path):
    """Contract between the two CI steps: flaky_tests.py report JSON -> failure_triage.py --flaky-json.

    A test that fails then passes on the same revision is flaky in history; when it
    fails again, triage must mark its cluster known-flaky.
    """
    import flaky_tests

    def junit(status):
        body = "" if status == "passed" else '<failure message="AssertionError: timed out">tb</failure>'
        path = tmp_path / f"junit-{status}.xml"
        path.write_text(
            '<?xml version="1.0"?><testsuites><testsuite name="pytest">'
            f'<testcase classname="tests.api.test_seat" name="test_hold" time="0.1">{body}</testcase>'
            "</testsuite></testsuites>",
            encoding="utf-8",
        )
        return path

    history = tmp_path / "history.json"
    rev = "b" * 40
    for attempt, status in ((1, "failed"), (2, "passed")):
        assert (
            flaky_tests.main(
                [
                    "record",
                    "--history",
                    str(history),
                    "--junit-xml",
                    str(junit(status)),
                    "--revision",
                    rev,
                    "--run-id",
                    "7",
                    "--attempt",
                    str(attempt),
                ]
            )
            == 0
        )
    quarantine = tmp_path / "quarantine.json"
    quarantine.write_text(json.dumps({"quarantined_tests": []}), encoding="utf-8")
    flaky_json = tmp_path / "flaky-report.json"
    flaky_tests.main(
        ["report", "--history", str(history), "--quarantine", str(quarantine), "--output-json", str(flaky_json)]
    )

    test_id = flaky_tests.pytest_test_id("tests.api.test_seat", "test_hold")
    triage_json = tmp_path / "triage.json"
    for revision, downgraded in ((rev, True), ("c" * 40, False)):
        assert (
            ft.main(
                [
                    "--junit-xml",
                    str(junit("failed")),
                    "--flaky-json",
                    str(flaky_json),
                    "--revision",
                    revision,
                    "--output-json",
                    str(triage_json),
                ]
            )
            == 0
        )
        clusters = json.loads(triage_json.read_text())["clusters"]
        assert len(clusters) == 1
        assert clusters[0]["known_flaky_tests"] == [test_id]
        assert (clusters[0]["flaky_this_revision"] == [test_id]) is downgraded
        assert (clusters[0]["category"] == "timing") is downgraded
