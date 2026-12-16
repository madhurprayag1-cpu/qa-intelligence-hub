"""S29 and P2-4: how vercel.json routes requests and how long the API may run.

S29: unknown non-API paths must get a real 404, not the SPA shell with 200
(soft 404). Vercel checks the filesystem first, then the rewrites, and serves
frontend/dist/404.html (copied from frontend/public/404.html) with status 404
when nothing matched. So the only rewrite to index.html is "/", and every path
an API prefix owns still goes to the Python function, whose unknown routes
answer FastAPI's JSON 404.

P2-4: the Python function has an explicit maxDuration that fits the slowest
legitimate route and stays within the Vercel Hobby limit (60 s).

Rewrite sources are matched the way Vercel does (path-to-regexp 6, case
insensitive, optional trailing delimiter); every source in vercel.json uses
only the forms _source_regex handles, and the test fails if one does not.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.core.ai_provider import CALL_DEADLINE_S
from app.core.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
FUNCTION = "/api/index.py"
SPA_SHELL = "/index.html"
NOT_FOUND_PAGE = REPO_ROOT / "frontend" / "public" / "404.html"
# Vercel Hobby caps a function's maxDuration at 60 seconds; the project must stay free.
HOBBY_MAX_DURATION_S = 60


def _source_regex(source: str) -> re.Pattern[str]:
    """path-to-regexp 6 (non-strict) for the source forms vercel.json uses:
    literal paths, a trailing "(.*)" group, and one whole-segment "(...)" group."""
    assert source.startswith("/"), source
    match = re.fullmatch(r"(/[^()]*)(\((.*)\))?", source)
    assert match, f"unsupported rewrite source form: {source}"
    literal, group = match.group(1), match.group(3)
    assert ":" not in literal and "*" not in literal, f"named parameters are not handled here: {source}"
    body = re.escape(literal) + (f"({group})" if group is not None else "")
    return re.compile(rf"^(?:{body})[/#?]?$", re.IGNORECASE)


def _destination(path: str) -> str | None:
    """Where Vercel sends a path that is not a static file: first matching rewrite."""
    for rule in CONFIG["rewrites"]:
        if _source_regex(rule["source"]).match(path):
            return rule["destination"]
    return None


def test_source_regex_matches_path_to_regexp():
    # Values checked against path-to-regexp 6.1.0, the matcher Vercel uses.
    assert _source_regex("/flights(.*)").match("/flights/12")
    assert _source_regex("/flights(.*)").match("/FLIGHTS")
    assert not _source_regex("/health").match("/healthz")
    assert _source_regex("/health").match("/health/")
    assert _source_regex("/").match("/")
    assert not _source_regex("/").match("/x")


def test_no_catch_all_rewrite_to_the_spa():
    spa_sources = [r["source"] for r in CONFIG["rewrites"] if r["destination"] == SPA_SHELL]
    assert spa_sources == ["/"], "only the app's own path may serve index.html"
    for rule in CONFIG["rewrites"]:
        assert rule["destination"] in {FUNCTION, SPA_SHELL}, rule


@pytest.mark.parametrize(
    "path",
    [
        "/smoke-check/deep-link",
        "/no-such-page",
        "/qa-platform",
        "/admin",
        "/wp-login.php",
        "/healthz",
        "/index.htm",
    ],
)
def test_unknown_paths_reach_no_rewrite(path):
    """No rewrite matches, so Vercel answers with 404.html and status 404."""
    assert _destination(path) is None


@pytest.mark.parametrize(
    "path",
    [
        "/api/does-not-exist",
        "/api/v2/flights",
        "/flights/no-such-route/x",
        "/qa/no-such-route",
        "/ai/no-such-route",
        "/healthcare/no-such-route",
        "/health/nope",
    ],
)
def test_unknown_api_paths_still_reach_the_function(path):
    """API prefixes keep going to FastAPI, which answers its JSON 404."""
    assert _destination(path) == FUNCTION


@pytest.mark.parametrize(
    "path",
    [
        "/health",
        "/auth/demo-session",
        "/airports",
        "/flights",
        "/search/flights",
        "/bookings/1",
        "/payments",
        "/ai/rag/query",
        "/qa/evidence/latest",
        "/quality-gate/runs",
        "/fintech/defects",
        "/healthcare/practitioners",
        "/telecom/plans",
        "/ecommerce/products",
        "/defects",
        "/orders",
        "/ancillaries",
        "/docs",
        "/redoc",
        "/openapi.json",
    ],
)
def test_known_api_paths_reach_the_function(path):
    assert _destination(path) == FUNCTION


def test_root_serves_the_spa_shell():
    assert _destination("/") == SPA_SHELL


def test_app_paths_in_frontend_match_vercel():
    """navigation.ts APP_PATHS (paths that render the app) are exactly what Vercel serves the shell at."""
    source = (REPO_ROOT / "frontend" / "src" / "navigation.ts").read_text(encoding="utf-8")
    match = re.search(r"export const APP_PATHS[^=]*=\s*\[([^\]]*)\]", source)
    assert match, "APP_PATHS not found in frontend/src/navigation.ts"
    app_paths = re.findall(r'"([^"]+)"', match.group(1))
    # "/index.html" is the built file itself (filesystem match, no rewrite needed).
    assert app_paths == ["/", "/index.html"]
    assert (REPO_ROOT / "frontend" / "index.html").is_file()


def test_not_found_page_is_static_and_csp_safe():
    html = NOT_FOUND_PAGE.read_text(encoding="utf-8")
    assert "<title>Page not found" in html
    assert 'href="/"' in html, "the 404 page links back to the app"
    assert 'name="robots" content="noindex"' in html
    # The enforced CSP allows no inline script; keep the page free of inline code and styles.
    assert re.search(r"<script\b", html, re.I) is None
    assert re.search(r"<style\b", html, re.I) is None
    assert re.search(r"\sstyle=", html, re.I) is None
    assert re.search(r"\son[a-z]+=", html, re.I) is None
    for href in re.findall(r'href="([^"]+)"', html):
        assert href.startswith("/") and not href.startswith("//"), f"404 page must use same-origin assets: {href}"
        if href != "/":
            assert (NOT_FOUND_PAGE.parent / href.lstrip("/")).is_file(), href


def test_api_unknown_route_answers_json_404(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


# --- P2-4: function duration -------------------------------------------------


def _max_duration() -> int:
    return CONFIG["functions"]["api/index.py"]["maxDuration"]


def test_python_function_has_explicit_max_duration_within_hobby_limit():
    value = _max_duration()
    assert isinstance(value, int) and not isinstance(value, bool)
    assert 1 <= value <= HOBBY_MAX_DURATION_S


def test_max_duration_fits_the_slowest_legitimate_route():
    """POST /ai/rag/query: one provider call (hard deadline CALL_DEADLINE_S, retries
    included) plus database work bounded by the statement timeout, plus cold start."""
    db_timeout_s = settings.db_statement_timeout_ms / 1000
    assert _max_duration() >= CALL_DEADLINE_S + db_timeout_s
    # Leave at least 10 s for a cold start (imports, first DB connection).
    assert _max_duration() - (CALL_DEADLINE_S + db_timeout_s) >= 10


def test_function_still_bundles_its_files():
    assert CONFIG["functions"]["api/index.py"]["includeFiles"] == (
        "{backend,domains,qa-engine,ai-engine,.qa,tests/catalog}/**"
    )
