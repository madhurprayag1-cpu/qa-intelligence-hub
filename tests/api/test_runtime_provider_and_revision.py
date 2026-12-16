"""One source of truth for the AI provider and the serving revision (roadmap P2-4, P3-10).

- GET /qa/ai/providers/status and GET /ai/providers both derive the active
  provider and its live/mock status from Settings (AI_PROVIDER), the same value
  get_ai_provider() uses. Before the fix the status endpoint read os.environ
  with a "gemini" default and called any configured key "LIVE".
- GET /qa/release/serving-revision reports the validated deployed revision
  (the same value as GET /health) and no longer exposes VERCEL_URL; the
  vercel_url field stays (always null, marked deprecated) so clients don't break.
"""

import pytest

from app.core import ai_provider as ai_provider_module
from app.core.ai_provider import (
    ClaudeProvider,
    GeminiProvider,
    MockAIProvider,
    OpenAIProvider,
    get_ai_provider,
)
from app.core.config import SUPPORTED_AI_PROVIDERS, settings
from app.schemas.qa import QaServingRevision

KEY_FIELDS = {"gemini": "gemini_api_key", "claude": "anthropic_api_key", "openai": "openai_api_key"}
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def no_keys(monkeypatch):
    for field in KEY_FIELDS.values():
        monkeypatch.setattr(settings, field, "")
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def _status(client):
    resp = client.get("/qa/ai/providers/status")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ai_providers(client):
    resp = client.get("/ai/providers")
    assert resp.status_code == 200, resp.text
    return resp.json()


# --------------------------------------------------------------------------- P2-4


def test_status_default_is_mock_not_gemini(client, no_keys, monkeypatch):
    # No AI_PROVIDER anywhere: Settings default "mock", not the old env default "gemini".
    monkeypatch.setattr(settings, "ai_provider", "mock")
    data = _status(client)
    assert data["active_provider"] == "mock"
    assert data["current_mode"] == "HERMETIC_OFFLINE_MOCK"


def test_status_reads_settings_not_os_environ(client, no_keys, monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")  # ignored: Settings is the only source
    monkeypatch.setattr(settings, "ai_provider", "claude")
    assert _status(client)["active_provider"] == "claude"


def test_status_keys_come_from_settings(client, no_keys, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-only-key")  # not in Settings: not configured
    monkeypatch.setattr(settings, "openai_api_key", "settings-key")
    providers = _status(client)["providers"]
    assert providers["gemini"]["configured"] is False
    assert providers["openai"]["configured"] is True


def test_mock_provider_with_a_key_present_is_not_live(client, no_keys, monkeypatch):
    # A key for an inactive provider does not make the active (mock) provider live.
    monkeypatch.setattr(settings, "ai_provider", "mock")
    monkeypatch.setattr(settings, "gemini_api_key", "some-key")
    monkeypatch.setenv("GEMINI_API_KEY", "some-key")
    assert _status(client)["current_mode"] == "HERMETIC_OFFLINE_MOCK"
    assert _ai_providers(client)["mock_active"] is True


def test_unknown_provider_reports_the_mock_the_factory_uses(client, no_keys, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "not-a-provider")
    assert isinstance(get_ai_provider(), MockAIProvider)
    assert _status(client)["active_provider"] == "mock"


@pytest.mark.parametrize("provider", SUPPORTED_AI_PROVIDERS)
@pytest.mark.parametrize("keyed", [True, False])
def test_both_endpoints_agree_on_provider_and_status(client, no_keys, monkeypatch, provider, keyed):
    monkeypatch.setattr(settings, "ai_provider", provider)
    if keyed and provider in KEY_FIELDS:
        monkeypatch.setattr(settings, KEY_FIELDS[provider], "configured-key")

    status = _status(client)
    listing = _ai_providers(client)
    built = get_ai_provider()
    live = provider != "mock" and keyed

    assert status["active_provider"] == provider == built.provider_name
    assert status["current_mode"] == ("LIVE_PROVIDER" if live else "HERMETIC_OFFLINE_MOCK")
    assert listing["mock_active"] is (not live) is built.is_mock
    # /ai/providers names the active provider's model, never a placeholder.
    assert listing["provider"] == listing["active_provider"] == built.model_name
    assert listing["provider"] != "MockAIProvider"


def test_provider_status_is_the_single_function(no_keys, monkeypatch):
    from app.core.ai_provider import provider_status

    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "k")
    status = provider_status()
    assert status["active_provider"] == "openai"
    assert status["current_mode"] == "LIVE_PROVIDER"
    assert status["providers"]["mock"]["configured"] is True


def test_provider_objects_expose_identity():
    assert (MockAIProvider().provider_name, MockAIProvider().is_mock) == ("mock", True)
    for cls, name in ((GeminiProvider, "gemini"), (ClaudeProvider, "claude"), (OpenAIProvider, "openai")):
        assert cls(api_key="").is_mock is True  # keyless: deterministic offline answer
        keyed = cls(api_key="k", model="m-1")
        assert (keyed.provider_name, keyed.is_mock, keyed.model_name) == (name, False, "m-1")


def test_runtime_router_does_not_read_ai_env_directly():
    import inspect

    from app.routers.qa import runtime

    import re

    source = inspect.getsource(runtime)
    assert "os.environ" not in source
    # The only environment reads left are Vercel's deployment metadata.
    assert set(re.findall(r'getenv\("([A-Z_]+)"', source)) == {"VERCEL_ENV", "VERCEL_REGION"}
    assert ai_provider_module.provider_status is runtime.provider_status


# --------------------------------------------------------------------------- P3-10


def _revision(client):
    resp = client.get("/qa/release/serving-revision")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_serving_revision_matches_health_revision(client, monkeypatch):
    monkeypatch.setattr(settings, "app_revision", SHA.upper())
    monkeypatch.setattr(settings, "vercel_git_commit_sha", "")
    data = _revision(client)
    assert data["serving_sha"] == SHA
    assert data["serving_sha"] == client.get("/health").json()["revision"]


def test_serving_revision_never_echoes_an_invalid_sha(client, monkeypatch):
    monkeypatch.setattr(settings, "app_revision", "")
    monkeypatch.setattr(settings, "vercel_git_commit_sha", "")
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "<script>not-a-sha</script>")
    monkeypatch.setenv("GITHUB_SHA", "also not a sha")
    assert _revision(client)["serving_sha"] == "unknown"


def test_serving_revision_uses_vercel_commit_sha_from_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "app_revision", "")
    monkeypatch.setattr(settings, "vercel_git_commit_sha", SHA)
    assert _revision(client)["serving_sha"] == SHA


def test_serving_revision_keeps_vercel_url_field_but_null(client, monkeypatch):
    monkeypatch.setenv("VERCEL_URL", "qa-intelligence-hub-git-branch-abc123.vercel.app")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("VERCEL_REGION", "fra1")
    data = _revision(client)
    assert "vercel_url" in data and data["vercel_url"] is None
    assert data["vercel_environment"] == "preview"
    assert data["vercel_region"] == "fra1"
    assert set(data) == {
        "status",
        "application_version",
        "environment",
        "serving_sha",
        "vercel_environment",
        "vercel_url",
        "vercel_region",
    }


def test_vercel_url_is_marked_deprecated_in_the_schema():
    prop = QaServingRevision.model_json_schema()["properties"]["vercel_url"]
    assert prop.get("deprecated") is True
    assert "deprecated" in prop.get("description", "").lower()
