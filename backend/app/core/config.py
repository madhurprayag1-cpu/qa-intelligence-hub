import re
from pathlib import Path
from typing import List, Optional, Union
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# AI providers get_ai_provider() can build. "mock" is the offline default.
SUPPORTED_AI_PROVIDERS = ("mock", "gemini", "claude", "openai")
# Domain packs under domains/ (domain_registry.auto_discover); kept in sync by
# tests/unit/test_config_validation.py.
SUPPORTED_QA_DOMAINS = ("airline", "healthcare", "fintech", "ecommerce", "telecom")
DEFAULT_QA_DOMAIN = "airline"
# Values safe to echo in an error: short identifiers, never a key or a URL.
_ECHOABLE_VALUE = re.compile(r"[a-z0-9_.-]{1,32}")

UNKNOWN_REVISION = "unknown"
# A git commit SHA, short (7) to full (40) hex. Anything else is never echoed.
_REVISION_PATTERN = re.compile(r"[0-9a-f]{7,40}")


def resolve_revision(*candidates: Optional[str]) -> str:
    """Deployed git commit SHA from the first non-empty candidate.

    The first non-empty value wins and is validated; an invalid value gives
    ``"unknown"`` rather than falling through, so a misconfigured override is
    visible instead of silently masked.
    """
    for candidate in candidates:
        value = (candidate or "").strip().lower()
        if value:
            return value if _REVISION_PATTERN.fullmatch(value) else UNKNOWN_REVISION
    return UNKNOWN_REVISION


class Settings(BaseSettings):
    app_name: str = "QA Intelligence Hub API"
    app_version: str = "0.1.0"
    environment: str = "development"
    # Deployed commit, reported by GET /health. APP_REVISION wins; Vercel sets
    # VERCEL_GIT_COMMIT_SHA at runtime. Validated by resolve_revision().
    app_revision: str = ""
    vercel_git_commit_sha: str = ""
    jwt_secret: str = ""
    api_prefix: str = "/api/v1"

    database_url: str = "sqlite:///./qa_intelligence.db"
    # Bound how long a PostgreSQL connect or readiness query may block, so a
    # stalled database fails fast instead of hanging until a platform timeout.
    db_connect_timeout_seconds: int = 5
    health_db_statement_timeout_ms: int = 2000
    # Per-transaction PostgreSQL guards for the app engine (roadmap P2-8),
    # applied with SET LOCAL at the start of every transaction so they also
    # work through Neon's PgBouncer pooler (transaction mode), which rejects
    # the startup "options" parameter. 0 turns a guard off. Not used by
    # migrations (backend/vercel_migrate.py sets its own) or SQLite.
    db_statement_timeout_ms: int = Field(default=15000, ge=0)
    db_idle_in_transaction_timeout_ms: int = Field(default=30000, ge=0)

    cors_origins: Union[List[str], str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    # The only source for the active provider: get_ai_provider() and the
    # provider status endpoint both read it. "mock" keeps local dev offline.
    ai_provider: str = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    qa_domain: str = DEFAULT_QA_DOMAIN
    log_level: str = "INFO"
    # QA_ORCHESTRATOR_RUN_ENABLED=false turns off POST /qa/orchestrator/run
    # (it starts the live test orchestrator). Default true keeps today's behaviour.
    qa_orchestrator_run_enabled: bool = True

    @model_validator(mode="after")
    def normalize_settings(self) -> "Settings":
        # 1. Normalize database URL for PostgreSQL psycopg3 driver compatibility
        url = self.database_url
        if url.startswith("postgres://"):
            self.database_url = url.replace("postgres://", "postgresql+psycopg://", 1)
        elif url.startswith("postgresql://") and not url.startswith("postgresql+psycopg://"):
            self.database_url = url.replace("postgresql://", "postgresql+psycopg://", 1)

        # 2. Normalize CORS origins if provided as comma-separated string
        if isinstance(self.cors_origins, str):
            self.cors_origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]

        # 3. Normalize QA domain (blank means the default, as in domain_registry)
        self.qa_domain = (self.qa_domain or "").strip().lower() or DEFAULT_QA_DOMAIN

        # 4. Normalize AI provider and log level
        self.ai_provider = (self.ai_provider or "").strip().lower() or "mock"
        self.log_level = (self.log_level or "").strip().upper() or "INFO"

        return self

    model_config = SettingsConfigDict(
        env_file=(BASE_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        # A pydantic error would otherwise print every input value, API keys
        # and the database URL (with its password) included.
        hide_input_in_errors=True,
    )


class ConfigurationError(RuntimeError):
    """The app must not start with this configuration. Messages never hold secrets."""


def _echo(value: str) -> str:
    return f"'{value}'" if _ECHOABLE_VALUE.fullmatch(value) else "(value hidden)"


def validate_settings(cfg: Settings, *, deployed: bool) -> None:
    """Refuse to boot with a configuration that would silently misbehave.

    Everywhere: QA_DOMAIN must name a supported domain pack (it used to fall
    back to airline without a word). In a deployed environment (``deployed``
    comes from production_safety.is_production_runtime) also: DATABASE_URL
    must be PostgreSQL and AI_PROVIDER must be a supported provider. Raises
    ConfigurationError listing every problem; no secret or URL is echoed.
    """
    problems: list[str] = []
    if cfg.qa_domain not in SUPPORTED_QA_DOMAINS:
        problems.append(
            f"QA_DOMAIN {_echo(cfg.qa_domain)} is not supported; "
            f"use one of: {', '.join(SUPPORTED_QA_DOMAINS)}"
        )
    if deployed:
        if not cfg.database_url.strip().lower().startswith("postgresql"):
            problems.append(
                "DATABASE_URL must be a PostgreSQL URL in a deployed environment "
                "(SQLite and other databases are for local development only)"
            )
        if cfg.ai_provider not in SUPPORTED_AI_PROVIDERS:
            problems.append(
                f"AI_PROVIDER {_echo(cfg.ai_provider)} is not supported; "
                f"use one of: {', '.join(SUPPORTED_AI_PROVIDERS)}"
            )
    if problems:
        raise ConfigurationError("Invalid configuration: " + "; ".join(problems))


settings = Settings()