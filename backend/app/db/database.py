from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


def engine_connect_args(database_url: str) -> dict:
    """Driver connect options. libpq waits forever by default, so set a bound."""
    if database_url.startswith("postgresql"):
        return {"connect_timeout": settings.db_connect_timeout_seconds}
    return {}


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args=engine_connect_args(settings.database_url),
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()