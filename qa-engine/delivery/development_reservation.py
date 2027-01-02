"""Create-only reservation store for the owner development operation.

Implements ``DevelopmentReservationStore`` on an atomic create-only ref
namespace (a ref can be created once and never updated). State is the set of
refs that exist for one key, so a loser of a race, a replay and a duplicate
task all fail closed at the same atomic step. Nothing here dispatches a
worker, publishes, or releases; it only records one-use claims.

Known limits (not hidden):
- The lease expiry travels in the returned reservation, it is not stored
  durably. Claim refuses an expired or mismatched reservation, but a lost
  reservation object cannot be recovered from the store.
- Exclusivity is per owner issue (one active task per issue, any packet).
  Cross-issue path overlap is NOT enforced here.
- ``reconcile`` fails closed: no authenticated terminal observer is wired.
- Claim refs must be protected from update/deletion on the real backend.
"""

from __future__ import annotations

import hashlib
import subprocess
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
    def create(self, ref: str) -> bool:
        """Atomically create ``ref``; False if it already exists."""

    def exists(self, ref: str) -> bool: ...


def key_for(request: DevelopmentClaimRequest) -> str:
    """Stable key per repository and owner issue (one task per issue, one use)."""
    if request.operation != "development":
        raise ReservationError("Wrong operation")
    raw = f"{request.repository_id}:{request.owner_id}:{request.issue_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _token(request: DevelopmentClaimRequest, expires_at: datetime) -> str:
    raw = f"{key_for(request)}:{request.packet_digest}:{request.requirement_digest}:{expires_at.isoformat()}"
    return hashlib.sha256(raw.encode()).hexdigest()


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
        if not self._b.create(self._ref("reserved", key)):
            raise ReservationError("Reservation lost the race; no dispatch")
        expires = now + LEASE
        return DevelopmentReservation(request, _token(request, expires), expires)

    def revoke(self, request: DevelopmentClaimRequest, now: datetime) -> None:
        # Persisted even if the reservation is unknown, so a later reserve fails.
        self._b.create(self._ref("revoked", key_for(request)))

    def claim(self, reservation: DevelopmentReservation, now: datetime) -> None:
        request = reservation.request
        key = key_for(request)
        if reservation.lease_token != _token(request, reservation.expires_at):
            raise ReservationError("Lease token mismatch")
        if now >= reservation.expires_at:
            raise ReservationError("Lease expired; no dispatch")
        if not self._b.exists(self._ref("reserved", key)):
            raise ReservationError("No reservation")
        if self._b.exists(self._ref("revoked", key)):
            raise ReservationError("Reservation revoked")
        if not self._b.create(self._ref("claimed", key)):
            raise ReservationError("Already claimed; replay refused")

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

    def create(self, ref: str) -> bool:
        head = self._git("rev-parse", "HEAD").stdout.strip()
        zero = "0" * 40
        return self._git("update-ref", ref, head, zero).returncode == 0

    def exists(self, ref: str) -> bool:
        return self._git("show-ref", "--verify", "--quiet", ref).returncode == 0
