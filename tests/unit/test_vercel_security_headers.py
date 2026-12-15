"""P2-10: security response headers served by Vercel for every route.

Parses vercel.json and checks the headers block. The CSP is report-only; the
inline theme script in frontend/index.html is allowed by hash, so this test
recomputes the hash to catch drift when that script changes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((REPO_ROOT / "vercel.json").read_text())


def _all_routes_headers() -> dict[str, str]:
    blocks = [b for b in CONFIG.get("headers", []) if b.get("source") == "/(.*)"]
    assert len(blocks) == 1, "expected exactly one headers block for source '/(.*)'"
    return {h["key"]: h["value"] for h in blocks[0]["headers"]}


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


def test_enforced_csp_only_blocks_framing():
    # The only enforced CSP directive is frame-ancestors (same effect as X-Frame-Options DENY).
    enforced = _csp_directives(_all_routes_headers()["Content-Security-Policy"])
    assert enforced == {"frame-ancestors": ["'none'"]}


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


def test_csp_script_hash_matches_inline_script_in_index_html():
    html = (REPO_ROOT / "frontend" / "index.html").read_text()
    inline = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert inline, "expected the inline theme script in frontend/index.html"
    csp = _csp_directives(_all_routes_headers()["Content-Security-Policy-Report-Only"])
    for body in inline:
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in csp["script-src"], "update the CSP hash for the inline script"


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
    assert rewrites[-1] == {"source": "/(.*)", "destination": "/index.html"}
    assert {"source": "/api/(.*)", "destination": "/api/index.py"} in rewrites
