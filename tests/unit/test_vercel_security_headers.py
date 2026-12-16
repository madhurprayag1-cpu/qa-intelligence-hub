"""P2-10: security response headers served by Vercel for every route.

Parses vercel.json and checks the headers blocks. script-src is enforced for
every path except FastAPI's /docs and /redoc (Swagger UI and ReDoc load their
scripts from a CDN and run an inline script); the rest of the policy (styles,
fonts, images, connections) stays report-only because the app still sets
inline style attributes. The inline theme script in frontend/index.html is
allowed by hash, so this test recomputes the hash to catch drift when that
script changes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((REPO_ROOT / "vercel.json").read_text())


APP_CSP_SOURCE = "/((?!(?:docs|redoc)(?:/|$)).*)"
API_DOCS_CSP_SOURCE = "/((?:docs|redoc)(?:/.*)?)"


def _block(source: str) -> dict[str, str]:
    blocks = [b for b in CONFIG.get("headers", []) if b.get("source") == source]
    assert len(blocks) == 1, f"expected exactly one headers block for source {source!r}"
    return {h["key"]: h["value"] for h in blocks[0]["headers"]}


def _all_routes_headers() -> dict[str, str]:
    return _block("/(.*)")


def _source_regex(source: str) -> re.Pattern[str]:
    """path-to-regexp 6 (Vercel's matcher) for a "/(<regex>)" source."""
    match = re.fullmatch(r"/\((.*)\)", source)
    assert match, source
    return re.compile(rf"^(?:/({match.group(1)}))[/#?]?$", re.IGNORECASE)


def _enforced_csp() -> dict[str, list[str]]:
    return _csp_directives(_block(APP_CSP_SOURCE)["Content-Security-Policy"])


def _csp_directives(value: str) -> dict[str, list[str]]:
    directives: dict[str, list[str]] = {}
    for part in value.split(";"):
        tokens = part.split()
        if tokens:
            directives[tokens[0]] = tokens[1:]
    return directives


def test_static_security_headers_present_for_all_routes():
    headers = _all_routes_headers()
    assert headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"


def test_enforced_csp_restricts_scripts_to_same_origin():
    """script-src is enforced: only same-origin files plus the hashed theme script."""
    enforced = _enforced_csp()
    assert set(enforced) == {"script-src", "object-src", "base-uri", "frame-ancestors"}
    script_src = enforced["script-src"]
    assert script_src[0] == "'self'"
    assert len(script_src) == 2 and re.fullmatch(r"'sha256-[A-Za-z0-9+/]{43}='", script_src[1]), script_src
    assert enforced["object-src"] == ["'none'"]
    assert enforced["base-uri"] == ["'self'"]
    assert enforced["frame-ancestors"] == ["'none'"]


def test_enforced_csp_allows_no_unsafe_or_remote_scripts():
    for directive, sources in _enforced_csp().items():
        for source in sources:
            assert source not in {"'unsafe-inline'", "'unsafe-eval'", "'unsafe-hashes'", "*", "data:", "blob:"}, (
                directive,
                source,
            )
            assert "://" not in source and not source.endswith(":"), (directive, source)


def test_api_docs_keep_only_framing_protection():
    """Swagger UI (/docs) and ReDoc (/redoc) need CDN and inline scripts, so script-src is not enforced there."""
    assert _block(API_DOCS_CSP_SOURCE) == {"Content-Security-Policy": "frame-ancestors 'none'"}


def test_one_enforced_csp_per_path():
    """The two CSP blocks split every path between them, so no path gets two or none."""
    assert "Content-Security-Policy" not in _all_routes_headers()
    csp_blocks = [
        b["source"] for b in CONFIG["headers"] if any(h["key"] == "Content-Security-Policy" for h in b["headers"])
    ]
    assert sorted(csp_blocks) == sorted([APP_CSP_SOURCE, API_DOCS_CSP_SOURCE])
    app, docs = _source_regex(APP_CSP_SOURCE), _source_regex(API_DOCS_CSP_SOURCE)
    for path in [
        "/",
        "/index.html",
        "/assets/index-abc.js",
        "/fonts/Inter-Regular.woff2",
        "/404.html",
        "/no-such-page",
        "/health",
        "/qa/evidence/latest",
        "/openapi.json",
        "/docsx",
        "/redocly",
        "/_vercel/insights/script.js",
    ]:
        assert app.match(path) and not docs.match(path), path
    for path in ["/docs", "/docs/", "/redoc", "/docs/oauth2-redirect", "/DOCS"]:
        assert docs.match(path) and not app.match(path), path


def test_csp_is_report_only_and_restrictive():
    csp = _csp_directives(_all_routes_headers()["Content-Security-Policy-Report-Only"])
    assert csp["default-src"] == ["'self'"]
    assert csp["object-src"] == ["'none'"]
    assert csp["frame-ancestors"] == ["'none'"]
    assert csp["base-uri"] == ["'self'"]
    assert csp["connect-src"] == ["'self'"], "frontend calls the API same-origin via rewrites"
    # Fonts are self-hosted under frontend/public/fonts: no third-party font CDN.
    assert csp["style-src"] == ["'self'"]
    assert csp["font-src"] == ["'self'"]
    for directive, sources in csp.items():
        assert "'unsafe-eval'" not in sources, directive
        assert "*" not in sources, directive
    assert "'unsafe-inline'" not in csp["script-src"]


class _InlineScripts(HTMLParser):
    """Collects the body of every <script> without a src attribute (any tag case)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.bodies: list[str] = []
        self._current: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and not any(name == "src" for name, _ in attrs):
            self._current = []

    def handle_data(self, data):
        if self._current is not None:
            self._current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._current is not None:
            self.bodies.append("".join(self._current))
            self._current = None


def _inline_scripts(html: str) -> list[str]:
    parser = _InlineScripts()
    parser.feed(html)
    parser.close()
    return parser.bodies


def test_csp_script_hash_matches_inline_script_in_index_html():
    html = (REPO_ROOT / "frontend" / "index.html").read_text()
    inline = _inline_scripts(html)
    assert inline, "expected the inline theme script in frontend/index.html"
    report_only = _csp_directives(_all_routes_headers()["Content-Security-Policy-Report-Only"])
    enforced = _enforced_csp()
    for body in inline:
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in enforced["script-src"], "update the enforced CSP hash for the inline script"
        assert f"'sha256-{digest}'" in report_only["script-src"], "update the report-only CSP hash too"
    # One hash per inline script, and no stale ones left behind.
    assert len(enforced["script-src"]) == 1 + len(inline)


def test_index_html_loads_scripts_from_same_origin_only():
    """Vite rewrites the entry to /assets/*.js; nothing may come from another host."""
    html = (REPO_ROOT / "frontend" / "index.html").read_text()
    for src in re.findall(r"<script\b[^>]*\bsrc=\"([^\"]+)\"", html):
        assert src.startswith("/") and not src.startswith("//"), src
    assert re.search(r"\son[a-z]+=", html, re.I) is None, "inline event handlers are blocked by the enforced CSP"


def test_index_html_loads_no_third_party_fonts():
    html = (REPO_ROOT / "frontend" / "index.html").read_text()
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html
    fonts = REPO_ROOT / "frontend" / "public" / "fonts"
    css = (REPO_ROOT / "frontend" / "src" / "index.css").read_text()
    urls = re.findall(r"url\('(/fonts/[^']+)'\)", css)
    assert len(urls) == 8, urls
    for url in urls:
        assert (fonts / url.removeprefix("/fonts/")).is_file(), url
    assert sorted(p.name for p in fonts.glob("*-OFL.txt")) == ["Inter-OFL.txt", "JetBrainsMono-OFL.txt"]


def test_existing_rewrites_kept():
    rewrites = CONFIG["rewrites"]
    # S29: the SPA shell is served at "/" only (see test_vercel_routing.py).
    assert rewrites[-1] == {"source": "/", "destination": "/index.html"}
    assert {"source": "/api/(.*)", "destination": "/api/index.py"} in rewrites
