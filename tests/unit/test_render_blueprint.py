"""render.yaml must not pin an AI model that differs from the app's default (gap review S21).

The blueprint pinned GEMINI_MODEL=gemini-1.5-flash (retired) while the backend
default (Settings.gemini_model) is a newer model. Plain-text parsing: CI's
backend job has no PyYAML.
"""

import re
from pathlib import Path

from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
RENDER = REPO_ROOT / "render.yaml"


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
