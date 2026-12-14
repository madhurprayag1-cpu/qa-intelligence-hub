"""Every API operation must be called by at least one test (gap review S7 / N2).

The inventory comes from the app's OpenAPI document. An operation counts as
tested when some test file calls it with the matching method, for example
``client.post("/telecom/reset")`` or a ``("post", "/qa/...")`` parametrize
tuple. Path parameters match either a literal segment or an f-string
placeholder. Operations still without a test must be listed in
``UNTESTED_ALLOWLIST`` with a reason; stale allow-list entries fail too.
"""
import re
from pathlib import Path

from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_DIRS = (REPO_ROOT / "tests", REPO_ROOT / "backend" / "tests")
THIS_FILE = Path(__file__).resolve()

# (METHOD, path) -> reason. Keep this empty unless a route genuinely cannot be
# called from a hermetic test yet. Routes in ecommerce/qa/payments/bookings
# whose behaviour open PRs are changing go here rather than getting tests that
# pin soon-to-change behaviour.
UNTESTED_ALLOWLIST: dict[tuple[str, str], str] = {}

_PARAM = r"(?:\{[^}]*\}|[^\"'/?\s{}]+)"


def _api_operations() -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


def _test_source() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for directory in TEST_DIRS
        for path in directory.rglob("*.py")
        if path.resolve() != THIS_FILE
    )


def _call_pattern(method: str, path: str) -> re.Pattern:
    segments = re.split(r"(\{[^}]*\})", path)
    route = "".join(_PARAM if part.startswith("{") else re.escape(part) for part in segments)
    route += r"(?![\w/-])"
    method = re.escape(method.lower())
    return re.compile(
        rf"\.{method}\(\s*f?[\"']{route}|[\"']{method}[\"']\s*,\s*f?[\"']{route}",
        re.IGNORECASE,
    )


def _untested_operations() -> set[tuple[str, str]]:
    source = _test_source()
    return {op for op in _api_operations() if not _call_pattern(*op).search(source)}


def test_inventory_finds_the_api():
    operations = _api_operations()
    assert len(operations) >= 100
    assert ("POST", "/telecom/reset") in operations
    assert ("GET", "/flights/search") in operations


def test_matcher_requires_the_method_and_the_whole_path():
    pattern = _call_pattern("GET", "/telecom/subscribers/{msisdn}")
    assert pattern.search('client.get(f"/telecom/subscribers/{sub.msisdn}")')
    assert pattern.search('client.get("/telecom/subscribers/+14155550100?x=1")')
    assert not pattern.search('client.post("/telecom/subscribers/+14155550100")')
    assert not pattern.search('client.get(f"/telecom/subscribers/{sub.msisdn}/cdrs")')
    assert _call_pattern("POST", "/qa/requirements/analyze").search('("post", "/qa/requirements/analyze",')


def test_every_api_operation_has_an_http_test():
    missing = _untested_operations() - set(UNTESTED_ALLOWLIST)

    assert not missing, (
        "API operations with no HTTP test (add a test under tests/api, or add the "
        "operation to UNTESTED_ALLOWLIST with a reason): "
        + ", ".join(f"{method} {path}" for method, path in sorted(missing))
    )


def test_allowlist_has_no_stale_entries():
    operations = _api_operations()
    unknown = set(UNTESTED_ALLOWLIST) - operations
    now_tested = set(UNTESTED_ALLOWLIST) - _untested_operations()

    assert not unknown, f"Allow-listed operations that no longer exist: {sorted(unknown)}"
    assert not now_tested, f"Allow-listed operations that now have tests; remove them: {sorted(now_tested)}"
    assert all(reason.strip() for reason in UNTESTED_ALLOWLIST.values())
