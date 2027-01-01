"""Synthetic transactional reservation state, not native activation or an effect executor.

The SQLite adapter is a local reference for tests only. Production needs a separately
authorized protected transactional backend, trusted clock, and native re-verification
immediately before each effect. Database CAS is not atomic with GitHub/Vercel writes:
after dispatch, ambiguity must be independently reconciled, never blindly retried.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal, Protocol

from autonomous.owner_receipts import (
    MAX_AGE,
    MAX_ATTEMPTS,
    MAX_RUNTIME_SECONDS,
    OWNER_ID,
    REPOSITORY_ID,
    Receipt,
)
from autonomous.unattended_policy import REPOSITORY, ROUTINE_PATHS

_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_EVENT = re.compile(r"[A-Za-z0-9_.:/-]{1,256}")


class StateBlocked(ValueError):
    """No reservation or retry may proceed."""


@dataclass(frozen=True)
class Lease:
    receipt_id: int
    idempotency_key: str
    token: str
    candidate_sha: str
    operation: str
    attempt: int
    expires_at: datetime


@dataclass(frozen=True)
class TerminalObservation:
    """Output of an authenticated, separately trusted native verifier.

    No production verifier is supplied by this local reference. Its native
    implementation must establish an immutable event and that no later effect
    can occur before attesting NOT_APPLIED; expiry and an absent alias are
    insufficient. A digest alone is not authentication.
    """

    lease_token: str
    idempotency_key: str
    candidate_sha: str
    operation: str
    receipt_id: int
    attempt: int
    outcome: Literal["APPLIED", "NOT_APPLIED"]
    native_event_ref: str
    proof_sha256: str
    observed_at: datetime
    authenticated: bool
    native_terminal: bool
    no_future_dispatch: bool


class TerminalVerifier(Protocol):
    """Trusted observation interface, not a caller-provided outcome."""

    def observe(self, lease: Lease, now: datetime) -> TerminalObservation: ...


class ProtectedReservationState(Protocol):
    """Reference contract; protected real backend not provisioned or activated."""

    def pin(self, receipt: Receipt, now: datetime) -> None: ...
    def revoke(self, receipt_id: int, now: datetime) -> None: ...
    def reserve(
        self,
        receipt: Receipt,
        candidate_sha: str,
        operation: str,
        now: datetime,
        lease_seconds: int,
        spend_usd_cents: int = 0,
    ) -> Lease: ...
    def claim(self, receipt: Receipt, lease: Lease, now: datetime) -> None: ...
    def mark_ambiguous(self, lease: Lease, now: datetime) -> None: ...
    def release_expired(self, lease: Lease, now: datetime) -> None: ...
    def reconcile(self, lease: Lease, now: datetime) -> None: ...


def _utc(value: datetime) -> float:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StateBlocked("Trusted timezone-aware clock required")
    return value.astimezone(timezone.utc).timestamp()


def _is_id(value: object) -> bool:
    return type(value) is int and value > 0


def _fingerprint(receipt: Receipt) -> str:
    """Include protected pin, exact scope and limit values; not a caller-supplied digest."""
    if not isinstance(receipt, Receipt):
        raise StateBlocked("Verified owner receipt required")
    s, p = receipt.scope, receipt.pin
    if (
        receipt.repository_id != REPOSITORY_ID
        or s.repository != REPOSITORY
        or s.owner_id != OWNER_ID
        or not _is_id(receipt.issue_number)
        or not _is_id(receipt.issue_id)
        or not _is_id(p.comment_id)
        or not _SHA.fullmatch(receipt.base_sha)
        or not _SHA.fullmatch(s.policy_sha)
        or not _DIGEST.fullmatch(receipt.requirement_digest)
        or not _DIGEST.fullmatch(p.body_digest)
        or s.requirement_id != f"GH-{receipt.issue_number}"
        or receipt.purpose not in {"merge", "release"}
        or not s.allowed_paths
        or len(set(s.allowed_paths)) != len(s.allowed_paths)
        or not set(s.allowed_paths) <= ROUTINE_PATHS
        or not _is_id(receipt.max_attempts)
        or receipt.max_attempts > MAX_ATTEMPTS
        or not _is_id(receipt.max_runtime_seconds)
        or receipt.max_runtime_seconds > MAX_RUNTIME_SECONDS
        or _utc(p.issued_at) != _utc(s.issued_at)
        or _utc(s.issued_at) >= _utc(s.expires_at)
        or _utc(s.expires_at) - _utc(s.issued_at) > MAX_AGE.total_seconds()
    ):
        raise StateBlocked("Receipt mismatch or outside policy")
    exact = {
        "receipt_id": p.comment_id,
        "body_digest": p.body_digest,
        "repository": s.repository,
        "repository_id": receipt.repository_id,
        "owner_id": s.owner_id,
        "issue_number": receipt.issue_number,
        "issue_id": receipt.issue_id,
        "requirement_id": s.requirement_id,
        "requirement_digest": receipt.requirement_digest,
        "base_sha": receipt.base_sha,
        "purpose": receipt.purpose,
        "allowed_paths": s.allowed_paths,
        "policy_sha": s.policy_sha,
        "issued_at": _utc(s.issued_at),
        "expires_at": _utc(s.expires_at),
        "max_attempts": receipt.max_attempts,
        "max_runtime_seconds": receipt.max_runtime_seconds,
        "max_spend_usd_cents": 0,
    }
    return hashlib.sha256(json.dumps(exact, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class SQLiteOwnerState:
    """Local synthetic adapter. Do not use this file as production owner authority."""

    def __init__(self, path: Path, verifier: TerminalVerifier | None = None):
        self.path = Path(path)
        self._verifier = verifier
        if str(path) == ":memory:":
            raise StateBlocked("Shared file required for transactional concurrent tests")
        with self._transaction() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS receipt (
                id INTEGER PRIMARY KEY, digest TEXT NOT NULL, last_seen REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, reserved_seconds INTEGER NOT NULL DEFAULT 0,
                candidate_sha TEXT, operation TEXT, effect_key TEXT UNIQUE)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS revocation (
                receipt_id INTEGER PRIMARY KEY, observed_at REAL NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS lease (
                token TEXT PRIMARY KEY, receipt_id INTEGER NOT NULL REFERENCES receipt(id),
                effect_key TEXT NOT NULL, candidate_sha TEXT NOT NULL, operation TEXT NOT NULL,
                attempt INTEGER NOT NULL, expires_at REAL NOT NULL, state TEXT NOT NULL,
                proof_sha256 TEXT, dispatched_at REAL, terminal_event_ref TEXT,
                terminal_observed_at REAL, UNIQUE(receipt_id, attempt))"""
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(lease)")}
            if "dispatched_at" not in columns:
                # Old caller-authored terminal results cannot establish native
                # reconciliation. Never silently unlock them on schema upgrade.
                db.execute("ALTER TABLE lease ADD COLUMN dispatched_at REAL")
                db.execute("ALTER TABLE lease ADD COLUMN terminal_event_ref TEXT")
                db.execute("ALTER TABLE lease ADD COLUMN terminal_observed_at REAL")
                db.execute(
                    "UPDATE lease SET state='AMBIGUOUS' WHERE state NOT IN ('RESERVED','DISPATCHED','AMBIGUOUS')"
                )
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS lease_terminal_event ON lease(terminal_event_ref)")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _fresh(receipt: Receipt, instant: float) -> None:
        if not _utc(receipt.scope.issued_at) <= instant < _utc(receipt.scope.expires_at):
            raise StateBlocked("Receipt not active in its UTC validity window")

    @staticmethod
    def _scope(db: sqlite3.Connection, receipt: Receipt, instant: float) -> sqlite3.Row:
        digest = _fingerprint(receipt)
        rid = receipt.pin.comment_id
        SQLiteOwnerState._fresh(receipt, instant)
        if receipt.pinned_for_effect is not True:
            raise StateBlocked("Receipt must be reverified against protected pin")
        row = db.execute("SELECT * FROM receipt WHERE id=?", (rid,)).fetchone()
        if row is None or row["digest"] != digest:
            raise StateBlocked("Protected pin missing or immutable receipt changed")
        if instant < row["last_seen"]:
            raise StateBlocked("Trusted clock moved backwards")
        if db.execute("SELECT 1 FROM revocation WHERE receipt_id=?", (rid,)).fetchone():
            raise StateBlocked("Receipt permanently revoked")
        db.execute("UPDATE receipt SET last_seen=? WHERE id=?", (instant, rid))
        return row

    def pin(self, receipt: Receipt, now: datetime) -> None:
        """Enroll a native-verified immutable receipt, not authority to dispatch."""
        digest = _fingerprint(receipt)
        instant = _utc(now)
        self._fresh(receipt, instant)
        with self._transaction() as db:
            rid = receipt.pin.comment_id
            if db.execute("SELECT 1 FROM revocation WHERE receipt_id=?", (rid,)).fetchone():
                raise StateBlocked("Receipt permanently revoked")
            current = db.execute("SELECT * FROM receipt WHERE id=?", (rid,)).fetchone()
            if current is not None and (current["digest"] != digest or instant < current["last_seen"]):
                raise StateBlocked("Immutable receipt or trusted clock mismatch")
            db.execute("INSERT OR IGNORE INTO receipt(id,digest,last_seen) VALUES (?,?,?)", (rid, digest, instant))
            db.execute("UPDATE receipt SET last_seen=? WHERE id=?", (instant, rid))

    def revoke(self, receipt_id: int, now: datetime) -> None:
        """Permanent tombstone, including revocations seen before enrollment."""
        if not _is_id(receipt_id):
            raise StateBlocked("Invalid receipt identity")
        instant = _utc(now)
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO revocation VALUES (?,?)", (receipt_id, instant))

    def reserve(
        self,
        receipt: Receipt,
        candidate_sha: str,
        operation: str,
        now: datetime,
        lease_seconds: int,
        spend_usd_cents: int = 0,
    ) -> Lease:
        """Atomically consume a bounded nonrefundable attempt/time budget and lease."""
        instant = _utc(now)
        _fingerprint(receipt)
        if (
            not isinstance(candidate_sha, str)
            or not _SHA.fullmatch(candidate_sha)
            or operation != receipt.purpose
            or not _is_id(lease_seconds)
            or type(spend_usd_cents) is not int
            or spend_usd_cents != 0
        ):
            raise StateBlocked("Exact candidate, operation, bounded duration and zero spend required")
        if candidate_sha == receipt.base_sha:
            raise StateBlocked("Candidate must differ from pinned base")
        rid = receipt.pin.comment_id
        # The native effect key must span receipt replacement: a freshly issued
        # receipt cannot make the same exact repository/candidate operation new.
        effect_key = hashlib.sha256(f"{REPOSITORY_ID}:{candidate_sha}:{operation}".encode()).hexdigest()
        token = secrets.token_hex(32)
        with self._transaction() as db:
            row = self._scope(db, receipt, instant)
            # One repository-wide mutex across merge/release, distinct receipts
            # and candidates. Expired unresolved effects are still unresolved.
            unresolved = db.execute(
                "SELECT 1 FROM lease WHERE state IN ('RESERVED','DISPATCHED','AMBIGUOUS') LIMIT 1"
            ).fetchone()
            if unresolved is not None:
                raise StateBlocked("Repository has an unresolved effect; reconcile before reserving")
            existing = db.execute("SELECT id FROM receipt WHERE effect_key=?", (effect_key,)).fetchone()
            if existing is not None and existing["id"] != rid:
                raise StateBlocked("Exact effect already belongs to another receipt")
            if row["effect_key"] is not None and row["effect_key"] != effect_key:
                raise StateBlocked("Candidate and operation already pinned; new receipt required")
            prior = db.execute(
                "SELECT * FROM lease WHERE receipt_id=? ORDER BY attempt DESC LIMIT 1", (rid,)
            ).fetchone()
            if prior and prior["state"] != "NOT_APPLIED":
                raise StateBlocked("Prior effect reserved, dispatched, ambiguous or applied; reconcile before retry")
            if (
                row["attempts"] >= receipt.max_attempts
                or row["reserved_seconds"] + lease_seconds > receipt.max_runtime_seconds
            ):
                raise StateBlocked("Attempt or runtime budget exhausted")
            expires = instant + lease_seconds
            if expires > _utc(receipt.scope.expires_at):
                raise StateBlocked("Lease exceeds receipt expiry")
            attempt = row["attempts"] + 1
            db.execute(
                """UPDATE receipt SET attempts=?, reserved_seconds=reserved_seconds+?,
                   candidate_sha=?, operation=?, effect_key=? WHERE id=?""",
                (attempt, lease_seconds, candidate_sha, operation, effect_key, rid),
            )
            db.execute(
                """INSERT INTO lease(token,receipt_id,effect_key,candidate_sha,operation,attempt,expires_at,state)
                   VALUES (?,?,?,?,?,?,?,'RESERVED')""",
                (token, rid, effect_key, candidate_sha, operation, attempt, expires),
            )
        return Lease(
            rid, effect_key, token, candidate_sha, operation, attempt, datetime.fromtimestamp(expires, timezone.utc)
        )

    @staticmethod
    def _lease(db: sqlite3.Connection, lease: Lease) -> sqlite3.Row:
        if (
            not isinstance(lease, Lease)
            or not _is_id(lease.receipt_id)
            or not _is_id(lease.attempt)
            or not isinstance(lease.token, str)
            or not isinstance(lease.idempotency_key, str)
            or not isinstance(lease.candidate_sha, str)
            or not isinstance(lease.operation, str)
        ):
            raise StateBlocked("Exact reservation required")
        row = db.execute("SELECT * FROM lease WHERE token=?", (lease.token,)).fetchone()
        if row is None or (
            row["receipt_id"],
            row["effect_key"],
            row["candidate_sha"],
            row["operation"],
            row["attempt"],
            row["expires_at"],
        ) != (
            lease.receipt_id,
            lease.idempotency_key,
            lease.candidate_sha,
            lease.operation,
            lease.attempt,
            _utc(lease.expires_at),
        ):
            raise StateBlocked("Lease identity mismatch")
        return row

    def claim(self, receipt: Receipt, lease: Lease, now: datetime) -> None:
        """One worker wins CAS before attempting an external effect (not performed here)."""
        instant = _utc(now)
        with self._transaction() as db:
            self._scope(db, receipt, instant)
            row = self._lease(db, lease)
            if lease.receipt_id != receipt.pin.comment_id or lease.operation != receipt.purpose:
                raise StateBlocked("Lease is outside owner receipt")
            if row["expires_at"] <= instant or row["state"] != "RESERVED":
                raise StateBlocked("Lease stale or already claimed; reconcile")
            # Old synthetic schema could contain several unresolved leases.
            # Do not dispatch a legacy reservation while another is unresolved.
            if db.execute(
                "SELECT 1 FROM lease WHERE token<>? AND state IN ('RESERVED','DISPATCHED','AMBIGUOUS') LIMIT 1",
                (lease.token,),
            ).fetchone():
                raise StateBlocked("Another repository effect is unresolved")
            changed = db.execute(
                "UPDATE lease SET state='DISPATCHED',dispatched_at=? WHERE token=? AND state='RESERVED'",
                (instant, lease.token),
            )
            if changed.rowcount != 1:
                raise StateBlocked("Lease claim conflict")

    def mark_ambiguous(self, lease: Lease, now: datetime) -> None:
        """Transport error/unknown outcome; does not grant retry."""
        instant = _utc(now)
        with self._transaction() as db:
            row = self._lease(db, lease)
            if row["state"] != "DISPATCHED":
                raise StateBlocked("No dispatched effect to mark ambiguous")
            scope = db.execute("SELECT last_seen FROM receipt WHERE id=?", (lease.receipt_id,)).fetchone()
            if instant < scope["last_seen"]:
                raise StateBlocked("Trusted clock moved backwards")
            db.execute("UPDATE receipt SET last_seen=? WHERE id=?", (instant, lease.receipt_id))
            db.execute("UPDATE lease SET state='AMBIGUOUS' WHERE token=?", (lease.token,))

    @staticmethod
    def _check_clock(db: sqlite3.Connection, lease: Lease, instant: float) -> None:
        scope = db.execute("SELECT last_seen FROM receipt WHERE id=?", (lease.receipt_id,)).fetchone()
        if instant < scope["last_seen"]:
            raise StateBlocked("Trusted clock moved backwards")

    def release_expired(self, lease: Lease, now: datetime) -> None:
        """Cancel only a never-dispatched expired reservation under the same transaction.

        A concurrent claim cannot win after this decision. This is an internal
        state fact, not a statement about an externally dispatched operation.
        """
        instant = _utc(now)
        with self._transaction() as db:
            row = self._lease(db, lease)
            self._check_clock(db, lease, instant)
            if row["state"] != "RESERVED" or row["dispatched_at"] is not None or row["expires_at"] > instant:
                raise StateBlocked("Only never-dispatched expired reservation can be released")
            db.execute("UPDATE receipt SET last_seen=? WHERE id=?", (instant, lease.receipt_id))
            db.execute("UPDATE lease SET state='NOT_APPLIED' WHERE token=?", (lease.token,))

    @staticmethod
    def _dispatched(db: sqlite3.Connection, lease: Lease, instant: float) -> sqlite3.Row:
        row = SQLiteOwnerState._lease(db, lease)
        SQLiteOwnerState._check_clock(db, lease, instant)
        if row["state"] not in {"DISPATCHED", "AMBIGUOUS"} or row["dispatched_at"] is None:
            raise StateBlocked("Dispatched effect with known dispatch time required")
        return row

    def reconcile(self, lease: Lease, now: datetime) -> None:
        """Accept only authenticated terminal observation from the configured verifier.

        The local lease, digest and elapsed time cannot fence provider effects.
        Missing/untrusted observations leave the repository quarantined.
        """
        instant = _utc(now)
        with self._transaction() as db:
            self._dispatched(db, lease, instant)
        if self._verifier is None:
            raise StateBlocked("Trusted native terminal verifier unavailable")
        # No DB lock while the trusted read-only verifier obtains its observation.
        try:
            observed = self._verifier.observe(lease, now)
        except Exception:  # noqa: BLE001 - verifier failure must leave state quarantined
            raise StateBlocked("Trusted native terminal observation unavailable") from None
        if (
            not isinstance(observed, TerminalObservation)
            or observed.authenticated is not True
            or observed.native_terminal is not True
            or not _is_id(observed.receipt_id)
            or not _is_id(observed.attempt)
            or (
                observed.lease_token,
                observed.idempotency_key,
                observed.candidate_sha,
                observed.operation,
                observed.receipt_id,
                observed.attempt,
            )
            != (
                lease.token,
                lease.idempotency_key,
                lease.candidate_sha,
                lease.operation,
                lease.receipt_id,
                lease.attempt,
            )
            or observed.outcome not in ("APPLIED", "NOT_APPLIED")
            or not isinstance(observed.proof_sha256, str)
            or not _DIGEST.fullmatch(observed.proof_sha256)
            or not isinstance(observed.native_event_ref, str)
            or not _EVENT.fullmatch(observed.native_event_ref)
            or (observed.outcome == "NOT_APPLIED" and observed.no_future_dispatch is not True)
        ):
            raise StateBlocked("Authenticated exact terminal observation required")
        observed_at = _utc(observed.observed_at)
        with self._transaction() as db:
            row = self._dispatched(db, lease, instant)
            if not row["dispatched_at"] <= observed_at <= instant:
                raise StateBlocked("Terminal observation outside exact dispatch window")
            if db.execute("SELECT 1 FROM lease WHERE terminal_event_ref=?", (observed.native_event_ref,)).fetchone():
                raise StateBlocked("Native terminal event already consumed")
            db.execute("UPDATE receipt SET last_seen=? WHERE id=?", (instant, lease.receipt_id))
            db.execute(
                """UPDATE lease SET state=?,proof_sha256=?,terminal_event_ref=?,terminal_observed_at=?
                   WHERE token=?""",
                (observed.outcome, observed.proof_sha256, observed.native_event_ref, observed_at, lease.token),
            )
