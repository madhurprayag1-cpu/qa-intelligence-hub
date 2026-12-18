"""Offline guards and config files shared by the live LLM eval tests (import-only).

A test module turns ``_no_real_embedding_calls`` on by importing it: the
fixture is autouse, so it applies to every test of each module that imports it.
"""

import json

import httpx
import pytest
import run_live_llm_eval as live


def no_network(request: httpx.Request) -> httpx.Response:
    return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "network disabled in tests"}})


@pytest.fixture(autouse=True)
def _no_real_embedding_calls(monkeypatch):
    """main() builds real Gemini embeddings when GEMINI_API_KEY is set; keep every test offline.

    Each embedding call is refused (HTTP 403, not retried) and the run falls back to the
    mock embedder. The real path is tested in test_live_llm_eval_embeddings.py.
    """
    monkeypatch.setattr(live, "EMBEDDING_HTTP_TRANSPORT", httpx.MockTransport(no_network))


def offline_config(tmp_path, **overrides):
    """The default live-eval config with no pacing, no rate-limit waits and the judge off, plus ``overrides``."""
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0, judge={"enabled": False})
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return path
