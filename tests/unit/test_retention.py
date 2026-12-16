"""scripts/retention.py: dry-run-by-default pruning of old telemetry rows (roadmap P2-16).

Each test builds its own temporary SQLite database from the models, so the
script's real SQL runs end to end. The last test runs the same counts and
deletes on the suite's database (PostgreSQL in CI) inside a transaction that
is rolled back.
"""

import importlib.util
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.db.database import Base, engine as app_engine
from conftest import _offline_engine
from app.models import ProductionIncidentModel, ProductionObservationModel, QualityGateRunModel

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "retention.py"
_spec = importlib.util.spec_from_file_location("retention", SCRIPT)
retention = importlib.util.module_from_spec(_spec)
sys.modules["retention"] = retention  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(retention)

NOW = datetime(2026, 12, 14, 12, 0)
TABLES = [QualityGateRunModel.__table__, ProductionObservationModel.__table__, ProductionIncidentModel.__table__]


def _seed(conn, now=NOW, prefix="T"):
    old, new = now - timedelta(days=400), now - timedelta(days=1)
    for n, created in enumerate((old, old, new)):
        conn.execute(
            QualityGateRunModel.__table__.insert().values(
                run_id=f"{prefix}-QG-{n}", policy_name="p", passed=True, status="PASSED", created_at=created
            )
        )
        conn.execute(
            ProductionObservationModel.__table__.insert().values(
                observation_id=f"{prefix}-OBS-{n}",
                source="s",
                signal="sig",
                status="ERROR",
                summary="x",
                details={},
                created_at=created,
            )
        )
    incidents = [
        ("RESOLVED-OLD", "RESOLVED", old, old),  # deleted
        ("RESOLVED-OLD-NO-DATE", "RESOLVED", old, None),  # deleted: falls back to created_at
        ("RESOLVED-RECENTLY", "RESOLVED", old, new),  # kept: resolved yesterday
        ("OPEN-OLD", "OPEN", old, None),  # kept: never delete an open incident
    ]
    for incident_id, status, created, resolved in incidents:
        conn.execute(
            ProductionIncidentModel.__table__.insert().values(
                incident_id=f"{prefix}-{incident_id}",
                severity="HIGH",
                status=status,
                summary="x",
                evidence={},
                created_at=created,
                resolved_at=resolved,
            )
        )


@pytest.fixture
def sqlite_url(tmp_path):
    url = f"sqlite:///{tmp_path / 'retention.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine, tables=TABLES)
    with engine.begin() as conn:
        _seed(conn)
    engine.dispose()
    return url


def _counts(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return {
                t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
                for t in ("quality_gate_runs", "production_observations", "production_incidents")
            }
    finally:
        engine.dispose()


def _main(*args, url):
    return retention.main([*args, "--database-url", url, "--now", NOW.isoformat()], environ={})


def test_dry_run_counts_and_deletes_nothing(sqlite_url, capsys):
    before = _counts(sqlite_url)
    assert _main(url=sqlite_url) == retention.EXIT_OK
    out = capsys.readouterr().out
    assert "dry run" in out
    assert "quality_gate_runs: quality gate runs older than 180 days" in out
    assert "2 would be deleted" in out  # gate runs, observations, incidents: 2 each
    assert _counts(sqlite_url) == before
    assert sqlite_url not in out


def test_apply_deletes_only_old_rows_and_never_open_incidents(sqlite_url, capsys):
    assert _main("--apply", url=sqlite_url) == retention.EXIT_OK
    assert "2 deleted" in capsys.readouterr().out
    assert _counts(sqlite_url) == {
        "quality_gate_runs": 1,
        "production_observations": 1,
        "production_incidents": 2,
    }
    engine = create_engine(sqlite_url)
    with engine.connect() as conn:
        kept = sorted(r[0] for r in conn.execute(text("SELECT incident_id FROM production_incidents")))
    engine.dispose()
    assert kept == ["T-OPEN-OLD", "T-RESOLVED-RECENTLY"]


def test_days_are_configurable_per_table(sqlite_url):
    assert _main("--apply", "--gate-runs-days", "500", url=sqlite_url) == retention.EXIT_OK
    counts = _counts(sqlite_url)
    assert counts["quality_gate_runs"] == 3  # nothing is 500 days old
    assert counts["production_observations"] == 1


def test_missing_table_is_skipped(tmp_path, capsys):
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine, tables=[QualityGateRunModel.__table__])
    engine.dispose()
    assert _main("--apply", url=url) == retention.EXIT_OK
    assert "production_incidents: resolved production incidents" in capsys.readouterr().out


@pytest.mark.parametrize("days", ["0", "6", "-30"])
def test_too_short_retention_is_rejected(days, sqlite_url):
    with pytest.raises(SystemExit) as exit_info:
        _main("--observations-days", days, url=sqlite_url)
    assert exit_info.value.code == 2


def test_no_database_url_is_an_error(capsys):
    assert retention.main([], environ={}) == retention.EXIT_ERROR
    assert "No database URL" in capsys.readouterr().err


def test_url_comes_from_environment_in_order():
    assert retention.resolve_url(None, {"DATABASE_URL": "b", "RETENTION_DATABASE_URL": "a"}) == "a"
    assert retention.resolve_url(None, {"DATABASE_URL": "b"}) == "b"
    assert retention.resolve_url("c", {"DATABASE_URL": "b"}) == "c"


def test_apply_on_a_remote_server_needs_the_host_typed_out(capsys):
    remote = "postgresql+psycopg://user:secret@db.example.com/prod"
    assert retention.main(["--apply", "--database-url", remote], environ={}) == retention.EXIT_ERROR
    err = capsys.readouterr().err
    assert "--confirm-host" in err and "secret" not in err
    assert retention.apply_refusal(remote, "other.example.com")
    assert retention.apply_refusal(remote, "db.example.com") is None
    assert retention.apply_refusal("postgresql+psycopg://qa@localhost:5499/qa", None) is None
    assert retention.apply_refusal("sqlite:///x.db", None) is None


def test_counts_and_deletes_on_the_suite_database():
    """Same SQL on the suite's database (PostgreSQL in CI), rolled back afterwards."""
    suite_engine = app_engine if "DATABASE_URL" in os.environ else _offline_engine
    with suite_engine.connect() as conn:
        transaction = conn.begin()
        try:
            far_future = datetime(2400, 1, 1)
            _seed(conn, now=far_future, prefix="RETENTION-TEST")
            days = {target.option: 30 for target in retention.TARGETS}
            # Rows of other tests are older than ~2399 too; count only ours.
            results = retention.run(conn, days, far_future, apply=False)
            assert all(r.matching is not None and r.matching >= 2 for r in results)
            retention.run(conn, days, far_future, apply=True)
            left = (
                conn.execute(
                    text("SELECT incident_id FROM production_incidents WHERE incident_id LIKE 'RETENTION-TEST-%'")
                )
                .scalars()
                .all()
            )
            assert sorted(left) == ["RETENTION-TEST-OPEN-OLD", "RETENTION-TEST-RESOLVED-RECENTLY"]
        finally:
            transaction.rollback()
