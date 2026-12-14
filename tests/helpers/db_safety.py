"""Guards that keep the test suite off shared and production databases.

The suite writes, updates and deletes rows. Running it with ``DATABASE_URL``
pointing at a shared or production server would change real data, so the root
test conftest refuses any database that is not SQLite or a server on this
machine (localhost / 127.0.0.1 / ::1 / a local socket) unless
``QA_ALLOW_NON_LOCAL_TEST_DB=1`` is set on purpose.

``REQUIRE_POSTGRES=1`` (meant for CI) makes the run fail instead of silently
skipping PostgreSQL-only tests: the configured database must be PostgreSQL and
any skipped test is reported as a failure.
"""

from collections.abc import Mapping

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

ALLOW_NON_LOCAL_ENV = "QA_ALLOW_NON_LOCAL_TEST_DB"
REQUIRE_POSTGRES_ENV = "REQUIRE_POSTGRES"
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _flag(env: Mapping[str, str], name: str) -> bool:
    return env.get(name, "").strip() == "1"


def database_host(url: str, env: Mapping[str, str] | None = None) -> str | None:
    """Host the URL connects to; ``None`` for SQLite or a local Unix socket.

    Never returns user name or password, so the result is safe to print.
    Raises ``ValueError`` if the URL cannot be parsed.
    """
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError) as exc:
        raise ValueError("unparseable database URL") from exc
    if parsed.get_backend_name() == "sqlite":
        return None
    host = parsed.host or parsed.query.get("host") or (env or {}).get("PGHOST") or ""
    if isinstance(host, tuple):  # repeated ?host= parameters
        host = host[0] if host else ""
    if not host or host.startswith("/"):
        return None  # libpq default / explicit Unix-domain socket on this machine
    return host


def is_local_database_url(url: str, env: Mapping[str, str] | None = None) -> bool:
    try:
        host = database_host(url, env)
    except ValueError:
        return False
    return host is None or host.lower().strip("[]") in LOCAL_HOSTS


def non_local_database_error(env: Mapping[str, str], effective_url: str | None) -> str | None:
    """Error message if the suite would touch a non-local database, else ``None``.

    Checks both ``DATABASE_URL`` from the environment and the URL the app
    settings actually resolved (which may come from a ``.env`` file).
    """
    if _flag(env, ALLOW_NON_LOCAL_ENV):
        return None
    for url in dict.fromkeys(u for u in (env.get("DATABASE_URL"), effective_url) if u):
        if is_local_database_url(url, env):
            continue
        try:
            where = f"host '{database_host(url, env)}'"
        except ValueError:
            where = "a database URL that could not be parsed"
        return (
            f"Refusing to run the test suite against {where}: tests write, update "
            "and delete rows. Use SQLite or a PostgreSQL server on localhost/127.0.0.1, "
            f"or set {ALLOW_NON_LOCAL_ENV}=1 if this server is a disposable test database."
        )
    return None


def postgres_required(env: Mapping[str, str]) -> bool:
    return _flag(env, REQUIRE_POSTGRES_ENV)


def require_postgres_error(env: Mapping[str, str], effective_url: str | None) -> str | None:
    """Error message if REQUIRE_POSTGRES=1 but the suite would not use PostgreSQL."""
    if not postgres_required(env):
        return None
    try:
        backend = make_url(effective_url or "").get_backend_name()
    except (ArgumentError, ValueError):
        backend = "unknown"
    if "DATABASE_URL" in env and backend == "postgresql":
        return None
    return (
        f"{REQUIRE_POSTGRES_ENV}=1 but the tests would run on '{backend}' "
        "(DATABASE_URL must be set to a PostgreSQL URL), so PostgreSQL-only tests would be skipped."
    )


def skip_reason(longrepr) -> str:
    """Reason text from a skipped test report's ``longrepr``."""
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2])
    return str(longrepr)
