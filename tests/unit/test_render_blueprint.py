"""render.yaml must not pin an AI model that differs from the app's default (gap review S21).

The blueprint pinned GEMINI_MODEL=gemini-1.5-flash (retired) while the backend
default (Settings.gemini_model) is a newer model. Plain-text parsing: CI's
backend job has no PyYAML.

The second half checks the files that start the stack outside Vercel: the
Render start script, the local Compose files, the nginx proxy and the start
lines that .github/workflows/quickstart-check.yml runs.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest
from app.core.config import Settings
from app.main import app
from tests.helpers.workflows import workflow_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]
RENDER = REPO_ROOT / "render.yaml"
QUICKSTART = REPO_ROOT / ".github" / "workflows" / "quickstart-check.yml"


def _env_values(text, key):
    pattern = rf"^\s*-\s*key:\s*{re.escape(key)}\s*\n\s*value:\s*[\"']?([^\"'\s]+)"
    return re.findall(pattern, text, re.M)


def _app_default_model():
    return Settings.model_fields["gemini_model"].default


def test_render_does_not_pin_a_gemini_model_other_than_the_app_default():
    text = RENDER.read_text(encoding="utf-8")
    pinned = _env_values(text, "GEMINI_MODEL")
    assert set(pinned) <= {_app_default_model()}, (
        f"render.yaml pins GEMINI_MODEL={pinned}; the backend default is {_app_default_model()}"
    )


def test_render_pins_no_retired_gemini_1_model():
    text = RENDER.read_text(encoding="utf-8")
    assert not re.search(r"gemini-1\.", text), "Gemini 1.x models are retired"


def test_render_ai_provider_is_supported():
    from app.core.config import SUPPORTED_AI_PROVIDERS

    providers = _env_values(RENDER.read_text(encoding="utf-8"), "AI_PROVIDER")
    assert providers and set(providers) <= set(SUPPORTED_AI_PROVIDERS)


def test_env_value_parser_reads_the_pinned_model():
    sample = "    envVars:\n      - key: GEMINI_MODEL\n        value: gemini-1.5-flash\n"
    assert _env_values(sample, "GEMINI_MODEL") == ["gemini-1.5-flash"]


# --- Starting the stack outside Vercel ---------------------------------------


def test_render_start_script_puts_every_code_folder_on_the_python_path(tmp_path):
    """Run the script with stub commands; read the path the server would get."""
    for name, body in {"alembic": "", "python": "", "uvicorn": 'printf "PATHS=%s\\n" "$PYTHONPATH"; pwd'}.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        ["sh", "backend/render_start.sh"], cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=True
    )
    paths = re.search(r"^PATHS=(.*)$", result.stdout, re.M).group(1).split(":")
    assert Path(result.stdout.splitlines()[-1]).resolve() == REPO_ROOT / "backend"
    folders = {(REPO_ROOT / "backend" / entry).resolve() for entry in paths}
    # The repo root holds the `domains` package that the routers import.
    assert {REPO_ROOT, REPO_ROOT / "backend", REPO_ROOT / "qa-engine", REPO_ROOT / "ai-engine"} <= folders


@pytest.mark.parametrize("name", ["compose.yaml", "compose.portfolio.yaml"])
def test_compose_mounts_the_postgres_18_volume_path_and_requires_credentials(name):
    text = (REPO_ROOT / "docker" / name).read_text(encoding="utf-8")
    assert re.search(r"^\s*image: postgres:18$", text, re.M)
    # postgres:18 and later declare VOLUME /var/lib/postgresql and refuse a
    # mount at the older /var/lib/postgresql/data (hub.docker.com/_/postgres).
    assert re.findall(r"^\s*- postgres_data:(\S+)$", text, re.M) == ["/var/lib/postgresql"]
    for variable in ("POSTGRES_USER", "POSTGRES_PASSWORD"):
        assert re.search(rf"^\s*{variable}: \$\{{{variable}:\?", text, re.M), f"{name}: {variable} must be required"


def _service(text, name):
    block = re.search(rf"^  {name}:\n((?:    .*\n|\n)+)", text, re.M)
    assert block, f"no service {name}"
    return block.group(1)


@pytest.mark.parametrize("name", ["compose.yaml", "compose.portfolio.yaml"])
def test_compose_database_check_uses_tcp(name):
    """While the image prepares a new volume it runs a temporary server that
    listens on the local socket only. A check over the socket answers too early."""
    postgres = _service((REPO_ROOT / "docker" / name).read_text(encoding="utf-8"), "postgres")
    assert re.search(r"^      test: .*\bpg_isready -h 127\.0\.0\.1 ", postgres, re.M)


def test_compose_backend_is_healthy_only_when_its_database_answers():
    backend = _service((REPO_ROOT / "docker" / "compose.portfolio.yaml").read_text(encoding="utf-8"), "backend")
    check = re.search(r"^    healthcheck:\n((?:      .*\n)+)", backend, re.M)
    assert check, "the backend service has no healthcheck"
    assert "http://127.0.0.1:8000/health/ready" in check.group(1)
    assert re.search(r"^      postgres:\n        condition: service_healthy$", backend, re.M)


def test_nginx_proxies_every_api_prefix():
    conf = (REPO_ROOT / "docker" / "nginx.conf").read_text(encoding="utf-8")
    prefixes = re.search(r"location ~ \^/\(([^)]+)\)", conf).group(1).split("|")
    api = {path.split("/")[1] for path in app.openapi()["paths"] if path != "/"}
    assert api - set(prefixes) == set(), "nginx answers these API paths with the UI page"


def test_quickstart_workflow_runs_the_documented_backend_start_lines():
    """The start lines run as written, on a checkout with no path set for them."""
    text = QUICKSTART.read_text(encoding="utf-8")
    local = workflow_jobs(text)["local"]
    positions = [
        local.index(line)
        for line in (
            "pip install -r requirements.txt",
            "export PYTHONPATH=.:..:../qa-engine:../ai-engine",
            "alembic upgrade head",
            "python -m app.db.init_db",
            "uvicorn app.main:app --reload --port 8000",
            "http://localhost:8000/airports",
        )
    ]
    assert positions == sorted(positions)
    assert "PYTHONPATH:" not in text


def test_quickstart_workflow_starts_the_full_compose_stack_with_throwaway_credentials():
    text = QUICKSTART.read_text(encoding="utf-8")
    compose = workflow_jobs(text)["compose"]
    assert "docker compose -f docker/compose.portfolio.yaml up --build --wait" in compose
    assert "http://localhost:8000/health/ready" in compose
    assert "github.run_id" in re.search(r"^      POSTGRES_PASSWORD: (.+)$", compose, re.M).group(1)
    assert "secrets." not in text
