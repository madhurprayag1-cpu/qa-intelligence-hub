"""Transport contract rehearsal; SQLite fake is NOT native PostgreSQL evidence."""

import re
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from autonomous.owner_state import StateBlocked
from autonomous.postgres_owner_state_reference import PostgresOwnerStateReference
from tests.unit.test_owner_state import HEAD, NOW, SyntheticVerifier, _receipt


class FakeConnection:
    """Records SQL contract while SQLite exercises shared state transitions."""

    autocommit = True

    def __init__(
        self, db_path, commands, *, role="qa_owner_ledger_runtime", login="qa_owner_ledger_runtime", mutex=True
    ):
        self.db = sqlite3.connect(db_path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.commands = commands
        self.role, self.login, self.mutex = role, login, mutex

    def execute(self, sql, params=()):
        self.commands.append(sql)
        if sql == "BEGIN ISOLATION LEVEL READ COMMITTED":
            return self.db.execute("BEGIN IMMEDIATE")
        if sql.startswith("SET LOCAL "):
            return self.db.execute("SELECT 1")
        if sql.startswith("SELECT current_user"):
            return self.db.execute("SELECT ? AS role, ? AS login", (self.role, self.login))
        if sql.startswith("SELECT repository_id FROM transaction_guard"):
            return self.db.execute("SELECT ? AS repository_id WHERE ?", (1388965427, self.mutex))
        return self.db.execute(sql.replace("%s", "?"), params)

    def close(self):
        self.db.close()


@pytest.fixture
def factory(tmp_path):
    from autonomous.owner_state import SQLiteOwnerState

    db = tmp_path / "reference.db"
    SQLiteOwnerState(db)
    commands = []
    return lambda **kw: FakeConnection(db, commands, **kw), commands


def test_transport_exact_lock_rollback_and_terminal_reconciliation(factory):
    connect, commands = factory
    state = PostgresOwnerStateReference(connect, SyntheticVerifier())
    receipt = _receipt()
    state.pin(receipt, NOW)
    lease = state.reserve(receipt, HEAD, "merge", NOW, 10)
    state.claim(receipt, lease, NOW)
    state.mark_ambiguous(lease, NOW)
    with pytest.raises(StateBlocked):
        state.reserve(receipt, HEAD, "merge", NOW + timedelta(seconds=11), 10)
    state.reconcile(lease, NOW + timedelta(seconds=11))
    assert state.reserve(receipt, HEAD, "merge", NOW + timedelta(seconds=12), 10).attempt == 2
    assert "ROLLBACK" in commands
    assert commands.count("BEGIN ISOLATION LEVEL READ COMMITTED") == sum(s.endswith("FOR UPDATE") for s in commands)
    assert not any("CREATE " in s or "ALTER " in s for s in commands)


@pytest.mark.parametrize("kwargs", [{"role": "wrong_role"}, {"login": "wrong_login"}, {"mutex": False}])
def test_role_or_mutex_mismatch_blocks_before_effect(factory, kwargs):
    connect, commands = factory
    state = PostgresOwnerStateReference(lambda: connect(**kwargs))
    with pytest.raises(StateBlocked):
        state.pin(_receipt(), NOW)
    assert "ROLLBACK" in commands
    assert not any(s.startswith("INSERT") for s in commands)


def test_revocation_before_pin_is_tombstone(factory):
    connect, _ = factory
    state = PostgresOwnerStateReference(connect)
    state.revoke(42, NOW)
    with pytest.raises(StateBlocked):
        state.pin(_receipt(), NOW)


def test_expired_dispatched_without_trusted_verifier_remains_quarantined(factory):
    connect, _ = factory
    state = PostgresOwnerStateReference(connect)
    receipt = _receipt()
    state.pin(receipt, NOW)
    lease = state.reserve(receipt, HEAD, "merge", NOW, 10)
    state.claim(receipt, lease, NOW)
    later = NOW + timedelta(seconds=11)
    with pytest.raises(StateBlocked):
        state.release_expired(lease, later)
    with pytest.raises(StateBlocked):
        state.reconcile(lease, later)
    with pytest.raises(StateBlocked):
        state.reserve(receipt, HEAD, "merge", later, 10)


def test_non_autocommit_session_rejected(factory):
    connect, commands = factory

    def wrong_connect():
        session = connect()
        session.autocommit = False
        return session

    with pytest.raises(StateBlocked):
        PostgresOwnerStateReference(wrong_connect).pin(_receipt(), NOW)
    assert not commands


def test_proposed_ddl_qualifies_all_created_relations():
    sql = (Path(__file__).resolve().parents[2] / "docs/reference/owner_ledger_stage_proposal.sql").read_text()
    assert re.findall(r"CREATE TABLE (\S+) \(", sql) == [
        "qa_owner_ledger.transaction_guard",
        "qa_owner_ledger.receipt",
        "qa_owner_ledger.revocation",
        "qa_owner_ledger.lease",
    ]
    assert re.findall(r"INSERT INTO (\S+) VALUES", sql) == ["qa_owner_ledger.transaction_guard"]
    assert re.findall(r"REFERENCES (\S+?)\(", sql) == ["qa_owner_ledger.receipt"]
    assert re.findall(r"CREATE UNIQUE INDEX (\S+) ON (\S+) ", sql) == [
        ("only_one_unresolved_effect", "qa_owner_ledger.lease")
    ]
