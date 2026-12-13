"""Guard against blocking database work on the FastAPI event loop.

Regression test for a defect found when the Playwright suite moved to parallel
workers: `async def` routes that used the synchronous SQLAlchemy session
(`Depends(get_db)`) ran blocking queries on the event loop. With more than a
few concurrent browsers the connection pool (5 + 10 overflow) ran dry, the
loop blocked on pool checkout, sessions could not be released, and every
endpoint, /health included, stopped answering until the pool timeout.

FastAPI runs plain `def` routes in its threadpool, so a route that takes a
synchronous Session must be `def` unless it genuinely awaits something.
"""

import ast
from pathlib import Path

ROUTERS_DIR = Path(__file__).resolve().parents[2] / "backend" / "app" / "routers"

# Async routes that use the sync Session but also await agent calls. They are
# rarely hit and not part of the parallel UI suite; listed explicitly so that
# no new route can join them unnoticed.
KNOWN_ASYNC_DB_ROUTES = {
    ("qa.py", "analyze_requirement"),
    ("qa.py", "record_production_observation"),
}


def _async_routes_using_sync_session():
    offenders = set()
    for path in sorted(ROUTERS_DIR.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.AsyncFunctionDef) and "get_db" in (ast.get_source_segment(source, node) or ""):
                offenders.add((path.name, node.name))
    return offenders


def test_routes_with_sync_session_do_not_run_on_event_loop():
    unexpected = _async_routes_using_sync_session() - KNOWN_ASYNC_DB_ROUTES
    assert not unexpected, (
        "These async routes run blocking SQLAlchemy calls on the event loop; "
        f"declare them with plain `def`: {sorted(unexpected)}"
    )


def test_known_exceptions_list_is_current():
    stale = KNOWN_ASYNC_DB_ROUTES - _async_routes_using_sync_session()
    assert not stale, f"Remove fixed routes from KNOWN_ASYNC_DB_ROUTES: {sorted(stale)}"
