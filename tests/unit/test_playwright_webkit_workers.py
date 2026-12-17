"""WebKit Playwright projects run at most 2 workers (card XB2).

Nightly dispatch 49886926830 measured the cause of the WebKit and
mobile-safari timeouts: with 4 workers on a 4-vCPU runner the WebKit web
processes kept load average at 18-19 with ~0% idle CPU, and each pointer
action waited seconds for a rendered frame. With 2 workers load fell to ~9
and the payment switching test took 11 s instead of 25 s. These plain-text
checks keep that limit on both WebKit projects and off the other projects.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAYWRIGHT_CONFIG = (REPO_ROOT / "playwright.config.ts").read_text(encoding="utf-8")


def _project_block(name: str) -> str:
    """Text of one entry in `projects`: from its name to the next project's name or the list's end."""
    assert PLAYWRIGHT_CONFIG.count(f'name: "{name}"') == 1, name
    after = PLAYWRIGHT_CONFIG.split(f'name: "{name}"', 1)[1]
    return re.split(r'name: "|^  \],$', after, maxsplit=1, flags=re.MULTILINE)[0]


def test_webkit_worker_limit_is_two():
    match = re.search(r"^const WEBKIT_WORKERS = (\d+);$", PLAYWRIGHT_CONFIG, re.MULTILINE)
    assert match, "playwright.config.ts must define WEBKIT_WORKERS"
    assert int(match.group(1)) == 2


@pytest.mark.parametrize("project", ["webkit", "mobile-safari"])
def test_webkit_projects_use_the_limit(project):
    assert "workers: WEBKIT_WORKERS," in _project_block(project)


@pytest.mark.parametrize("project", ["chromium", "firefox", "mobile-chrome"])
def test_other_projects_keep_the_global_worker_count(project):
    assert "workers:" not in _project_block(project)


def test_global_ci_worker_count_is_unchanged():
    assert 'workers: process.env.PW_WORKERS ? Number(process.env.PW_WORKERS) : process.env.CI ? 4 : "50%",' in (
        PLAYWRIGHT_CONFIG
    )
