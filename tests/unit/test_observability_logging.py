"""P2-6: JSON logging configured at startup, one line per request, safe request IDs."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.observability import JsonFormatter, resolve_request_id


def test_json_formatter_keeps_extra_fields_and_info_level():
    record = logging.LogRecord("qahub.test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    record.request_id = "req-1"
    record.status_code = 200
    line = json.loads(JsonFormatter().format(record))
    assert line["message"] == "hello world" and line["level"] == "INFO"
    assert line["request_id"] == "req-1" and line["status_code"] == 200
    assert "args" not in line and "msg" not in line


ROOT = Path(__file__).resolve().parents[2]

# Runs in a fresh interpreter: in this process, Alembic's fileConfig (run by the
# migration tests) replaces root handlers and disables existing loggers.
_STARTUP_PROBE = """
import json, logging
import app.main
from app.core.observability import JsonFormatter, configure_logging
root = logging.getLogger()
configure_logging("INFO")
ours = [h for h in root.handlers if getattr(h, "_qahub_json", False)]
assert len(ours) == 1 and isinstance(ours[0].formatter, JsonFormatter), root.handlers
assert root.getEffectiveLevel() == logging.INFO
logging.getLogger("qahub.probe").info("probe", extra={"request_id": "req-probe"})
"""


def test_app_startup_configures_one_json_handler_at_info():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VERCEL", "LOG_LEVEL"))}
    env.update(
        ENVIRONMENT="development",
        PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in (".", "backend", "qa-engine", "ai-engine")),
    )
    result = subprocess.run(
        [sys.executable, "-c", _STARTUP_PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    probe = [json.loads(line) for line in result.stderr.splitlines() if '"qahub.probe"' in line]
    assert probe and probe[0]["level"] == "INFO" and probe[0]["request_id"] == "req-probe"


def test_one_log_line_per_request(client, caplog, monkeypatch):
    # Alembic's fileConfig in the migration tests disables existing loggers.
    monkeypatch.setattr(logging.getLogger("qahub.observability"), "disabled", False)
    with caplog.at_level(logging.INFO, logger="qahub.observability"):
        response = client.get("/health?email=someone@example.com", headers={"X-Request-ID": "req-log-line-1"})
    lines = [r for r in caplog.records if r.name == "qahub.observability" and r.getMessage() == "request"]
    assert len(lines) == 1
    line = lines[0]
    assert (line.request_id, line.method, line.path, line.status_code) == (
        "req-log-line-1",
        "GET",
        "/health",
        response.status_code,
    )
    assert line.duration_ms >= 0
    assert "someone@example.com" not in JsonFormatter().format(line)


@pytest.mark.parametrize(
    "supplied",
    ["a" * 65, "bad id with spaces", "<script>alert(1)</script>", "id;drop", "ünïcode"],
)
def test_invalid_client_request_id_is_replaced(client, supplied):
    response = client.get("/health", headers={"X-Request-ID": supplied.encode("utf-8")})
    assert response.headers["X-Request-ID"] != supplied
    assert response.headers["X-Request-ID"].startswith("req_")


def test_valid_client_request_id_is_kept(client):
    supplied = "Ab9._-" + "x" * 58  # 64 chars, the maximum
    response = client.get("/health", headers={"X-Request-ID": supplied})
    assert response.headers["X-Request-ID"] == supplied


def test_resolve_request_id_falls_back_to_valid_correlation_id():
    assert resolve_request_id("bad id", "corr-42") == "corr-42"
    assert resolve_request_id(None, None).startswith("req_")
