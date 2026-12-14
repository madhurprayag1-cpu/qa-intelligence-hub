import re
from pathlib import Path
from typing import List, Optional, Union
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent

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

    cors_origins: Union[List[str], str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    ai_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-1.5-flash"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    qa_domain: str = "airline"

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

        # 3. Normalize QA domain
        if self.qa_domain:
            self.qa_domain = self.qa_domain.strip().lower()

        return self

    model_config = SettingsConfigDict(
        env_file=(BASE_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()