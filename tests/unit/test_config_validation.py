"""P2-5: Settings is the only config source and bad configuration refuses to boot."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core import ai_provider
from app.core.ai_provider import ClaudeProvider, GeminiProvider, MockAIProvider, OpenAIProvider, get_ai_provider
from app.core.config import (
    SUPPORTED_AI_PROVIDERS,
    SUPPORTED_QA_DOMAINS,
    ConfigurationError,
    Settings,
    settings,
    validate_settings,
)

ROOT = Path(__file__).resolve().parents[2]
PG_URL = "postgresql+psycopg://qa:pw-not-printed@db.example:5432/qa"


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_default_provider_is_mock_so_status_and_factory_agree(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    assert _settings().ai_provider == "mock"


def test_invalid_qa_domain_is_rejected_everywhere():
    with pytest.raises(ConfigurationError) as err:
        validate_settings(_settings(qa_domain="airlines"), deployed=False)
    assert "QA_DOMAIN 'airlines' is not supported" in str(err.value)
    assert "healthcare" in str(err.value)


@pytest.mark.parametrize("raw, expected", [("", "airline"), ("  FinTech ", "fintech")])
def test_qa_domain_is_normalized_and_accepted(raw, expected):
    cfg = _settings(qa_domain=raw)
    assert cfg.qa_domain == expected
    validate_settings(cfg, deployed=False)


def test_supported_domains_match_registered_domain_packs():
    from domain_registry import domain_registry

    domain_registry.auto_discover()
    assert sorted(SUPPORTED_QA_DOMAINS) == sorted(domain_registry.list_domain_ids())


def test_local_dev_may_use_sqlite_and_unknown_provider():
    validate_settings(_settings(database_url="sqlite:///./dev.db", ai_provider="nope"), deployed=False)


@pytest.mark.parametrize("provider", SUPPORTED_AI_PROVIDERS)
def test_deployed_accepts_postgres_and_known_provider(provider):
    validate_settings(_settings(database_url=PG_URL, ai_provider=provider), deployed=True)


def test_deployed_refuses_sqlite():
    with pytest.raises(ConfigurationError, match="DATABASE_URL must be a PostgreSQL URL"):
        validate_settings(_settings(database_url="sqlite:///./qa.db"), deployed=True)


def test_deployed_refuses_unknown_provider_without_echoing_secrets():
    # Built at runtime so secret scanners do not flag a fake key in the source.
    secret = "-".join(["sk", "live", "0123456789abcdef" * 2])
    with pytest.raises(ConfigurationError) as err:
        validate_settings(_settings(database_url=PG_URL, ai_provider=secret), deployed=True)
    message = str(err.value)
    assert "AI_PROVIDER (value hidden) is not supported" in message
    assert secret.lower() not in message.lower() and "pw-not-printed" not in message


def test_pydantic_errors_do_not_print_input_values():
    with pytest.raises(ValidationError) as err:
        _settings(db_connect_timeout_seconds="not-a-number", gemini_api_key="gk-secret-value-123")
    assert "gk-secret-value-123" not in str(err.value)
    assert "not-a-number" not in str(err.value)


def test_factory_reads_settings_not_os_environ(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "mock")  # ignored: Settings is the only source
    monkeypatch.setattr(settings, "ai_provider", "openai")
    assert isinstance(get_ai_provider(), OpenAIProvider)
    monkeypatch.setattr(settings, "ai_provider", "claude")
    assert isinstance(get_ai_provider(), ClaudeProvider)
    monkeypatch.setattr(settings, "ai_provider", "mock")
    assert isinstance(get_ai_provider(), MockAIProvider)


def test_providers_take_keys_and_model_from_settings(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-key-ignored")
    monkeypatch.setattr(settings, "gemini_api_key", "settings-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-test-model")
    monkeypatch.setattr(settings, "anthropic_api_key", "anthropic-settings-key")
    monkeypatch.setattr(settings, "openai_api_key", "openai-settings-key")
    gemini = GeminiProvider()
    assert (gemini.api_key, gemini.model) == ("settings-key", "gemini-test-model")
    assert GeminiProvider(model="gemini-explicit").model == "gemini-explicit"
    assert GeminiProvider(api_key="").api_key == ""  # explicit "" stays offline
    assert ClaudeProvider().api_key == "anthropic-settings-key"
    assert OpenAIProvider().api_key == "openai-settings-key"
    assert "getenv" not in Path(ai_provider.__file__).read_text()


def _boot(**overrides) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VERCEL", "QA_DOMAIN", "AI_PROVIDER"))}
    env.update(
        ENVIRONMENT="development",
        PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in (".", "backend", "qa-engine", "ai-engine")),
    )
    env.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", "import app.main"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_app_refuses_to_boot_with_invalid_qa_domain():
    result = _boot(QA_DOMAIN="not-a-domain")
    assert result.returncode != 0
    assert "ConfigurationError" in result.stderr and "QA_DOMAIN 'not-a-domain'" in result.stderr


def test_deployed_app_refuses_sqlite_without_printing_secrets():
    result = _boot(
        ENVIRONMENT="production",
        DATABASE_URL="sqlite:///./boot-check-pw-hidden.db",
        GEMINI_API_KEY="gk-boot-secret-987",
        AI_PROVIDER="gemini",
    )
    assert result.returncode != 0
    assert "DATABASE_URL must be a PostgreSQL URL" in result.stderr
    assert "gk-boot-secret-987" not in result.stderr
    assert "boot-check-pw-hidden" not in result.stderr
