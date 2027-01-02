"""The root .dockerignore keeps secrets and local state out of Docker build contexts.

Compose builds use the repository root as the context (docker/compose*.yaml,
``context: ..``), so one root file covers the backend and frontend images.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LINES = [ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if ln.strip()]
PATTERNS = {ln for ln in LINES if not ln.startswith("#")}


@pytest.mark.parametrize(
    "pattern", [".git", ".env", "**/.env", "**/.env.*", "*.pem", "*.key", "*.db", "**/.venv", "**/node_modules"]
)
def test_dockerignore_excludes_secrets_and_local_state(pattern):
    assert pattern in PATTERNS


def test_dockerignore_keeps_env_example_and_build_inputs():
    """Files the Dockerfiles COPY must not be ignored."""
    assert "!**/.env.example" in PATTERNS
    excluded_roots = {p.rstrip("/") for p in PATTERNS if "/" not in p.rstrip("/") and not p.startswith(("!", "*"))}
    copied = set()
    for dockerfile in (ROOT / "docker").glob("*.Dockerfile"):
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            m = re.match(r"COPY\s+(?!--from)(\S+)", line)
            if m:
                copied.add(m.group(1).split("/")[0].lstrip("."))
    copied.discard("autosdlc-sandbox.requirements.lock")
    assert copied, "expected COPY sources in the Dockerfiles"
    assert not (copied & {p.lstrip(".") for p in excluded_roots})
