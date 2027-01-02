"""Create-only reservation store for the owner development operation.

Implements ``DevelopmentReservationStore`` on an atomic create-only ref
namespace (a ref can be created once and never updated). State is the set of
refs that exist for one key, so a loser of a race, a replay and a duplicate
task all fail closed at the same atomic step. Nothing here dispatches a
worker, publishes, or releases; it only records one-use claims.

Known limits (not hidden):
- The reserved ref carries a durable payload (binding digest of the whole
  request, plus lease expiry). Claim re-reads it, so an altered reservation
  object (paths, base, digests, expiry) is refused.
- Exclusivity is per owner issue (one active task per issue, any packet).
  Cross-issue path overlap is NOT enforced here.
- ``reconcile`` fails closed: no authenticated terminal observer is wired.
- Claim refs must be protected from update/deletion on the real backend.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Protocol

from delivery.external_consumer_native import (
    DevelopmentClaimRequest,
    DevelopmentReservation,
    DevelopmentTerminalProof,
)

PREFIX = "refs/tags/autosdlc-dev/"
LEASE = timedelta(minutes=30)
_STATES = ("reserved", "claimed", "revoked", "ambiguous")


class ReservationError(RuntimeError):
    """Raised on any refusal; the caller must not dispatch."""


class RefBackend(Protocol):
    def create(self, ref: str, payload: str = "") -> bool:
        """Atomically create ``ref``; False only if it already exists.

        A storage failure must raise, never return False."""

    def exists(self, ref: str) -> bool: ...

    def read(self, ref: str) -> str | None: ...


def key_for(request: DevelopmentClaimRequest) -> str:
    """Stable key per repository and owner issue (one task per issue, one use)."""
    if request.operation != "development":
        raise ReservationError("Wrong operation")
    raw = f"{request.repository_id}:{request.owner_id}:{request.issue_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


def binding(request: DevelopmentClaimRequest) -> str:
    """Digest over every execution-relevant field of the request."""
    raw = json.dumps(asdict(request), sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _token(request: DevelopmentClaimRequest, expires_at: datetime) -> str:
    return hashlib.sha256(f"{binding(request)}:{expires_at.isoformat()}".encode()).hexdigest()


class RefReservationStore:
    def __init__(self, backend: RefBackend) -> None:
        self._b = backend

    def _ref(self, state: str, key: str) -> str:
        return f"{PREFIX}{state}/{key}"

    def _taken(self, key: str) -> bool:
        return any(self._b.exists(self._ref(s, key)) for s in _STATES)

    def reserve(self, request: DevelopmentClaimRequest, now: datetime) -> DevelopmentReservation:
        key = key_for(request)
        if self._taken(key):
            raise ReservationError("Issue already reserved; replay or duplicate refused")
        expires = now + LEASE
        payload = json.dumps({"binding": binding(request), "expires_at": expires.isoformat()})
        if not self._b.create(self._ref("reserved", key), payload):
            raise ReservationError("Reservation lost the race; no dispatch")
        return DevelopmentReservation(request, _token(request, expires), expires)

    def revoke(self, request: DevelopmentClaimRequest, now: datetime) -> None:
        # Persisted even if the reservation is unknown, so a later reserve fails.
        self._b.create(self._ref("revoked", key_for(request)))

    def _blocked(self, key: str) -> None:
        if self._b.exists(self._ref("revoked", key)):
            raise ReservationError("Reservation revoked")
        if self._b.exists(self._ref("ambiguous", key)):
            raise ReservationError("Ambiguous state; reconciliation required")

    def claim(self, reservation: DevelopmentReservation, now: datetime) -> None:
        request = reservation.request
        key = key_for(request)
        if reservation.lease_token != _token(request, reservation.expires_at):
            raise ReservationError("Lease token mismatch")
        raw = self._b.read(self._ref("reserved", key))
        if raw is None:
            raise ReservationError("No reservation")
        try:
            stored = json.loads(raw)
            stored_expiry = datetime.fromisoformat(stored["expires_at"])
            stored_binding = stored["binding"]
        except (ValueError, KeyError, TypeError):
            raise ReservationError("Unreadable reservation record") from None
        if stored_binding != binding(request) or stored_expiry != reservation.expires_at:
            raise ReservationError("Reservation does not match the stored request")
        if now >= stored_expiry:
            raise ReservationError("Lease expired; no dispatch")
        self._blocked(key)
        if not self._b.create(self._ref("claimed", key)):
            raise ReservationError("Already claimed; replay refused")
        # Re-check after the claim ref exists: a revoke or ambiguity persisted
        # in between must not leave a usable claim. The claim ref stays burnt.
        self._blocked(key)

    def mark_ambiguous(self, reservation: DevelopmentReservation, now: datetime) -> None:
        self._b.create(self._ref("ambiguous", key_for(reservation.request)))

    def reconcile(self, reservation: DevelopmentReservation, now: datetime) -> DevelopmentTerminalProof:
        raise ReservationError("No authenticated terminal observer wired; ambiguous stays ambiguous")


class LocalGitRefBackend:
    """Disposable local git repository backend (tests and rehearsal only)."""

    def __init__(self, git_dir: str) -> None:
        self._dir = git_dir

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", self._dir, *args], capture_output=True, text=True, check=False)

    def create(self, ref: str, payload: str = "") -> bool:
        tree = self._git("rev-parse", "HEAD^{tree}").stdout.strip()
        made = subprocess.run(
            [
                "git",
                "-C",
                self._dir,
                "-c",
                "user.name=r",
                "-c",
                "user.email=r@example.invalid",
                "commit-tree",
                tree,
                "-m",
                payload or "claim",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if made.returncode != 0:
            raise ReservationError("Ref storage failure; nothing persisted")
        if self._git("update-ref", ref, made.stdout.strip(), "0" * 40).returncode == 0:
            return True
        if self.exists(ref):
            return False
        raise ReservationError("Ref storage failure; nothing persisted")

    def read(self, ref: str) -> str | None:
        out = self._git("log", "-1", "--format=%B", ref)
        return out.stdout.strip() if out.returncode == 0 else None

    def exists(self, ref: str) -> bool:
        return self._git("show-ref", "--verify", "--quiet", ref).returncode == 0
