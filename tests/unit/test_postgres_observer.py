"""Guards for the review-only PostgreSQL observer (qa-engine/postgres_observer.py).

The runtime run needs a disposable PostgreSQL and happens in the
postgres-observer workflow. These tests run without a database.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "qa-engine" / "postgres_observer.py"


def _run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    import os

    return subprocess.run(
        [sys.executable, "-I", str(TOOL), "--repo", str(REPO), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        check=False,
    )


def test_plan_lists_sixty_cases_57_runtime_3_structural():
    result = _run("--plan")
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["case_count"] == 60
    assert plan["planned_runtime"] == 57
    kinds = [c["kind"] for c in plan["contracts"].values()]
    assert kinds.count("structural_unverified") == plan["structural_not_proven"] == 3


def test_run_is_refused_without_explicit_flag():
    result = _run()
    assert result.returncode != 0
    assert "explicit" in (result.stdout + result.stderr).lower()


def test_run_is_refused_for_non_disposable_dsn():
    for dsn in (
        "postgresql://u@db.example.com/qa_hub_proof_x",
        "postgresql://u@127.0.0.1/qa_intelligence",
        "",
    ):
        result = _run("--run-disposable-postgres", env={"QA_DISPOSABLE_POSTGRES_DSN": dsn})
        assert result.returncode != 0, dsn
        assert "Refused" in (result.stdout + result.stderr), dsn
