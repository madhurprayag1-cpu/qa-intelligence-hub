"""Synthetic owner-scope transaction tests; no native API, production state or effects."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from autonomous.owner_receipts import OWNER_ID, REPOSITORY_ID, Pin, Receipt
from autonomous.owner_state import SQLiteOwnerState, StateBlocked, TerminalObservation
from autonomous.unattended_policy import REPOSITORY, OwnerScope

NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
HEAD = "a" * 40
PROOF = "b" * 64


def _receipt(attempts=2, seconds=120):
    scope = OwnerScope(REPOSITORY, OWNER_ID, "GH-7", ("README.md",), "c" * 40, NOW, NOW + timedelta(hours=1))
    return Receipt(
        scope,
        "d" * 64,
        7,
        8,
        REPOSITORY_ID,
        "e" * 40,
        "merge",
        attempts,
        seconds,
        Pin(42, "f" * 64, NOW),
        True,
    )


class SyntheticVerifier:
    """A test fake only; no native provider or authentication is implemented."""

    def __init__(self):
        self.outcome = "NOT_APPLIED"
        self.changes = {}
        self.calls = 0

    def observe(self, lease, now):
        self.calls += 1
        return replace(
            TerminalObservation(
                lease.token,
                lease.idempotency_key,
                lease.candidate_sha,
                lease.operation,
                lease.receipt_id,
                lease.attempt,
                self.outcome,
                f"synthetic:{lease.token}",
                PROOF,
                now,
                True,
                True,
                True,
            ),
            **self.changes,
        )


def _store(tmp_path, receipt=None, verifier=None):
    store = SQLiteOwnerState(tmp_path / "synthetic.db", verifier)
    r = receipt or _receipt()
    store.pin(replace(r, pinned_for_effect=False), NOW)
    return store, r


def test_pin_immutable_and_unverified_receipt_blocks(tmp_path):
    store, r = _store(tmp_path)
    with pytest.raises(StateBlocked):
        store.reserve(replace(r, pinned_for_effect=False), HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.pin(replace(r, requirement_digest="a" * 64), NOW)
    with pytest.raises(StateBlocked):
        store.reserve(replace(r, max_attempts=3), HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "release", NOW, 10)
    assert store.reserve(r, HEAD, "merge", NOW, 10).attempt == 1


def test_concurrent_duplicate_reservations_and_claims(tmp_path):
    store, r = _store(tmp_path)

    def reserve():
        try:
            return store.reserve(r, HEAD, "merge", NOW, 10)
        except StateBlocked:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        leases = [v for v in pool.map(lambda _: reserve(), range(8)) if v is not None]
    assert len(leases) == 1

    def claim():
        try:
            store.claim(r, leases[0], NOW)
            return True
        except StateBlocked:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: claim(), range(8))) == 1


def test_revocation_tombstone_and_expiry(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.revoke(r.pin.comment_id, NOW)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, NOW)
    with pytest.raises(StateBlocked):
        store.pin(r, NOW)
    restarted = SQLiteOwnerState(store.path)
    with pytest.raises(StateBlocked):
        restarted.reserve(r, HEAD, "merge", NOW, 10)
    expired = replace(r, pin=replace(r.pin, comment_id=43))
    store.pin(expired, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(expired, HEAD, "merge", expired.scope.expires_at, 10)


def test_revocation_before_pin_is_permanent(tmp_path):
    store = SQLiteOwnerState(tmp_path / "local.db")
    r = _receipt()
    store.revoke(r.pin.comment_id, NOW)
    with pytest.raises(StateBlocked):
        store.pin(r, NOW)


def test_ambiguous_reconcile_before_retry_and_candidate_pinned(tmp_path):
    verifier = SyntheticVerifier()
    store, r = _store(tmp_path, verifier=verifier)
    first = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, first, NOW)
    store.mark_ambiguous(first, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", NOW, 10)
    verifier.changes = {"no_future_dispatch": False}
    with pytest.raises(StateBlocked):
        store.reconcile(first, NOW)
    later = NOW + timedelta(seconds=10)
    verifier.changes = {"proof_sha256": "invalid"}
    with pytest.raises(StateBlocked):
        store.reconcile(first, later)
    verifier.changes = {}
    store.reconcile(first, later)
    with pytest.raises(StateBlocked):
        store.reserve(r, "f" * 40, "merge", later, 10)
    second = store.reserve(r, HEAD, "merge", later, 10)
    assert second.attempt == 2 and second.idempotency_key == first.idempotency_key
    store.claim(r, second, later)
    verifier.outcome = "APPLIED"
    store.reconcile(second, later)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 10)
    with pytest.raises(StateBlocked):
        store.reconcile(second, later)


def test_expired_lease_never_claims_or_blind_retries(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, later)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 10)
    store.release_expired(lease, later)
    assert store.reserve(r, HEAD, "merge", later, 10).attempt == 2


def test_atomic_attempt_runtime_free_caps(tmp_path):
    store, r = _store(tmp_path, _receipt(attempts=2, seconds=10))
    for spend in [1, -1, True, 0.0]:
        with pytest.raises(StateBlocked):
            store.reserve(r, HEAD, "merge", NOW, 1, spend)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", NOW, 11)
    lease = store.reserve(r, HEAD, "merge", NOW, 7)
    later = NOW + timedelta(seconds=7)
    store.release_expired(lease, later)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 4)
    lease = store.reserve(r, HEAD, "merge", later, 3)
    end = later + timedelta(seconds=3)
    store.release_expired(lease, end)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", end, 1)


def test_tampered_lease_and_backward_clock_block(tmp_path):
    store, r = _store(tmp_path)
    later = NOW + timedelta(seconds=5)
    lease = store.reserve(r, HEAD, "merge", later, 10)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, NOW)
    with pytest.raises(StateBlocked):
        store.claim(r, replace(lease, candidate_sha="f" * 40), later)
    store.claim(r, lease, later)


def test_new_receipt_cannot_duplicate_native_candidate_operation(tmp_path):
    verifier = SyntheticVerifier()
    verifier.outcome = "APPLIED"
    store, r = _store(tmp_path, verifier=verifier)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    store.reconcile(lease, NOW)
    replacement = replace(r, pin=replace(r.pin, comment_id=43, body_digest="1" * 64))
    store.pin(replacement, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(replacement, HEAD, "merge", NOW, 10)


def test_repository_wide_reservation_blocks_distinct_candidate_and_operation(tmp_path):
    store, r = _store(tmp_path)
    replacement = replace(r, pin=replace(r.pin, comment_id=43, body_digest="1" * 64), purpose="release")
    store.pin(replacement, NOW)
    store.reserve(r, HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.reserve(replacement, "f" * 40, "release", NOW, 10)


def test_caller_digest_cannot_reconcile_dispatched_effect(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    # The old API is absent; a caller cannot supply its own terminal digest.
    with pytest.raises(TypeError):
        store.reconcile(lease, NOW + timedelta(seconds=10), "NOT_APPLIED", PROOF)
    with pytest.raises(StateBlocked):
        store.reconcile(lease, NOW + timedelta(seconds=10))


def _replacement(r, *, purpose="merge"):
    return replace(r, pin=replace(r.pin, comment_id=43, body_digest="1" * 64), purpose=purpose)


def test_concurrent_repository_reservation_has_single_winner_and_expiry_no_unlock(tmp_path):
    store, r = _store(tmp_path)
    other = _replacement(r, purpose="release")
    store.pin(other, NOW)

    def reserve(which):
        receipt, head = which
        try:
            return store.reserve(receipt, head, receipt.purpose, NOW, 10)
        except StateBlocked:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, [(r, HEAD), (other, "f" * 40)]))
    assert sum(v is not None for v in results) == 1
    winner = next(v for v in results if v is not None)
    loser, head = (other, "f" * 40) if results[0] is not None else (r, HEAD)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.reserve(loser, head, loser.purpose, later, 10)
    store.release_expired(winner, later)
    assert store.reserve(loser, head, loser.purpose, later, 10).attempt == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"authenticated": False},
        {"native_terminal": False},
        {"no_future_dispatch": False},
        {"lease_token": "wrong"},
        {"idempotency_key": "wrong"},
        {"candidate_sha": "f" * 40},
        {"operation": "release"},
        {"receipt_id": 999},
        {"attempt": 2},
        {"attempt": True},
        {"observed_at": NOW - timedelta(seconds=1)},
        {"observed_at": NOW + timedelta(hours=2)},
        {"proof_sha256": "invalid"},
        {"native_event_ref": ""},
    ],
)
def test_ambiguous_terminal_proof_must_be_exact_authentic_and_terminal(tmp_path, changes):
    verifier = SyntheticVerifier()
    verifier.changes = changes
    store, r = _store(tmp_path, verifier=verifier)
    other = _replacement(r)
    store.pin(other, NOW)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    store.mark_ambiguous(lease, NOW)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.reconcile(lease, later)
    with pytest.raises(StateBlocked):
        store.release_expired(lease, later)
    with pytest.raises(StateBlocked):
        store.reserve(other, "f" * 40, "merge", later, 10)
    verifier.changes = {}
    store.reconcile(lease, later)
    assert store.reserve(other, "f" * 40, "merge", later, 10).attempt == 1


def test_applied_before_dispatch_is_refused_even_by_injected_verifier(tmp_path):
    verifier = SyntheticVerifier()
    verifier.outcome = "APPLIED"
    store, r = _store(tmp_path, verifier=verifier)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.reconcile(lease, later)
    assert verifier.calls == 0
    with pytest.raises(StateBlocked):
        store.release_expired(lease, NOW)
    store.release_expired(lease, later)
    assert store.reserve(r, HEAD, "merge", later, 10).attempt == 2


def test_terminal_native_event_cannot_be_replayed_for_another_lease(tmp_path):
    verifier = SyntheticVerifier()
    verifier.changes = {"native_event_ref": "synthetic:terminal-event"}
    store, r = _store(tmp_path, verifier=verifier)
    first = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, first, NOW)
    store.reconcile(first, NOW)
    second = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, second, NOW)
    with pytest.raises(StateBlocked):
        store.reconcile(second, NOW)
    verifier.changes = {}
    store.reconcile(second, NOW)


def test_legacy_caller_terminal_record_is_quarantined_on_upgrade(tmp_path):
    verifier = SyntheticVerifier()
    store, r = _store(tmp_path, verifier=verifier)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    store.reconcile(lease, NOW)
    # Reconstruct the old local-only schema: its terminal records had only
    # caller-supplied digests, and no trustworthy dispatch/event metadata.
    with sqlite3.connect(store.path) as db:
        db.execute("DROP INDEX lease_terminal_event")
        for column in ("dispatched_at", "terminal_event_ref", "terminal_observed_at"):
            db.execute(f"ALTER TABLE lease DROP COLUMN {column}")
    restarted = SQLiteOwnerState(store.path, verifier)
    other = _replacement(r)
    restarted.pin(other, NOW)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        restarted.reconcile(lease, later)
    with pytest.raises(StateBlocked):
        restarted.release_expired(lease, later)
    with pytest.raises(StateBlocked):
        restarted.reserve(other, "f" * 40, "merge", later, 10)


def test_native_observer_unavailable_does_not_unlock(tmp_path):
    class Unavailable:
        def observe(self, lease, now):
            raise OSError("unavailable")

    store, r = _store(tmp_path, verifier=Unavailable())
    other = _replacement(r, purpose="release")
    store.pin(other, NOW)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    with pytest.raises(StateBlocked):
        store.reconcile(lease, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(other, "f" * 40, "release", NOW + timedelta(minutes=1), 10)
