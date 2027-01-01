"""Opt-in disposable PostgreSQL ledger rehearsal; never connects to DATABASE_URL.

Run only in an isolated, unprivileged test environment with PostgreSQL server
binaries installed. Missing binaries or any failed assertion exits nonzero.
"""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
ADMIN = "qa_ledger_test_admin"
RUNTIME = "qa_owner_ledger_runtime"
PORT = 5432


def commands(binary_dir: Path, directory: Path) -> tuple[list[str], list[str]]:
    """Only a private socket and fresh data directory, no TCP listener."""
    return (
        [
            str(binary_dir / "initdb"),
            "-D",
            str(directory / "data"),
            "--username",
            ADMIN,
            "--auth-local=trust",
            "--auth-host=reject",
            "--encoding=UTF8",
        ],
        [
            str(binary_dir / "postgres"),
            "-D",
            str(directory / "data"),
            "-h",
            "",
            "-k",
            str(directory),
            "-p",
            str(PORT),
            "-c",
            "unix_socket_permissions=0700",
        ],
    )


TRUSTED_BINARY_DIR = Path("/usr/lib/postgresql/16/bin")


def trusted_binary_tree(binary_dir: Path) -> None:
    """Reject symlinks and mutable or unprivileged installation components."""
    if binary_dir != TRUSTED_BINARY_DIR:
        raise RuntimeError("Use the trusted system directory /usr/lib/postgresql/16/bin")
    paths = [(path, stat.S_ISDIR) for path in reversed((binary_dir, *binary_dir.parents))]
    paths.extend((binary_dir / name, stat.S_ISREG) for name in ("initdb", "postgres"))
    for path, kind in paths:
        try:
            info = path.lstat()
        except FileNotFoundError as exc:
            raise RuntimeError("PostgreSQL server binaries unavailable; native rehearsal NOT MEASURED") from exc
        if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("Untrusted PostgreSQL installation owner, permissions or file type")
    if not all(os.access(binary_dir / name, os.X_OK) for name in ("initdb", "postgres")):
        raise RuntimeError("PostgreSQL server binaries unavailable; native rehearsal NOT MEASURED")


def subprocess_environment(directory: Path) -> dict[str, str]:
    """Do not inherit credentials, search paths or dynamic-loader variables."""
    return {"PATH": "/usr/bin", "LC_ALL": "C", "HOME": str(directory), "TMPDIR": str(directory)}


def preflight(binary_dir: Path) -> None:
    if not __debug__ or os.geteuid() == 0 or any(name.startswith(("PG", "LD_")) for name in os.environ):
        raise RuntimeError("Requires nonroot isolated runner without PG or loader environment overrides")
    trusted_binary_tree(binary_dir)


def verify_bootstrap(db) -> None:
    """Require exact login/role and UTF8 before any disposable ledger DDL."""
    row = db.execute(
        "SELECT current_user AS role, session_user AS login, "
        "current_setting('server_encoding') AS server_encoding, "
        "current_setting('client_encoding') AS client_encoding"
    ).fetchone()
    expected = {"role": ADMIN, "login": ADMIN, "server_encoding": "UTF8", "client_encoding": "UTF8"}
    if row != expected:
        # Fixed booleans only, no raw role, credential or connection values.
        observed = row if isinstance(row, dict) else {}
        checks = {field: observed.get(field) == value for field, value in expected.items()}
        raise RuntimeError(
            "Disposable PostgreSQL bootstrap mismatch "
            f"(exact role={checks['role']}, exact login={checks['login']}, "
            f"UTF8 server={checks['server_encoding']}, UTF8 client={checks['client_encoding']})"
        )


@contextmanager
def disposable_cluster(binary_dir: Path):
    preflight(binary_dir)
    import psycopg
    from psycopg.rows import dict_row

    with tempfile.TemporaryDirectory(prefix="qa-ledger-", dir="/tmp") as temporary:
        directory = Path(temporary)
        init, start = commands(binary_dir, directory)
        environment = subprocess_environment(directory)
        subprocess.run(
            init, check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment
        )
        with (directory / "server.log").open("wb") as log:
            server = subprocess.Popen(start, stdout=log, stderr=log, env=environment)
            try:

                def connect(user=RUNTIME):
                    return psycopg.connect(
                        host=temporary,
                        port=PORT,
                        dbname="postgres",
                        user=user,
                        connect_timeout=2,
                        autocommit=True,
                        row_factory=dict_row,
                    )

                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("Disposable PostgreSQL exited")
                    try:
                        with connect(ADMIN) as db:
                            verify_bootstrap(db)
                        break
                    except psycopg.OperationalError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Disposable PostgreSQL startup timed out")
                print("Disposable PostgreSQL bootstrap: exact login/role and UTF8 server/client verified")
                yield connect
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)


def configure(connect):
    """Apply proposal and exact narrow grants only inside the disposable cluster."""
    with connect(ADMIN) as db:
        db.execute("CREATE ROLE qa_owner_ledger_owner NOLOGIN")
        db.execute("CREATE ROLE qa_owner_ledger_runtime LOGIN NOINHERIT")
        db.execute("REVOKE TEMPORARY ON DATABASE postgres FROM PUBLIC")
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute((ROOT / "docs/reference/owner_ledger_stage_proposal.sql").read_text())
        db.execute("GRANT USAGE ON SCHEMA qa_owner_ledger TO qa_owner_ledger_runtime")
        db.execute("GRANT SELECT ON ALL TABLES IN SCHEMA qa_owner_ledger TO qa_owner_ledger_runtime")
        db.execute("GRANT UPDATE (repository_id) ON qa_owner_ledger.transaction_guard TO qa_owner_ledger_runtime")
        db.execute(
            "GRANT INSERT (id,digest,last_seen), UPDATE (last_seen,attempts,reserved_seconds,candidate_sha,operation,effect_key) ON qa_owner_ledger.receipt TO qa_owner_ledger_runtime"
        )
        db.execute("GRANT INSERT (receipt_id,observed_at) ON qa_owner_ledger.revocation TO qa_owner_ledger_runtime")
        db.execute(
            "GRANT INSERT (token,receipt_id,effect_key,candidate_sha,operation,attempt,expires_at,state), UPDATE (state,dispatched_at,proof_sha256,terminal_event_ref,terminal_observed_at) ON qa_owner_ledger.lease TO qa_owner_ledger_runtime"
        )


def exercise(connect):
    import psycopg
    from autonomous.owner_state import StateBlocked
    from autonomous.postgres_owner_state_reference import PostgresOwnerStateReference
    from tests.unit.test_owner_state import HEAD, NOW, SyntheticVerifier, _receipt

    def blocked(action, expected=StateBlocked):
        try:
            action()
        except expected:
            return
        raise AssertionError("Expected denial did not occur")

    configure(connect)
    state = PostgresOwnerStateReference(connect, SyntheticVerifier())
    r1 = _receipt()
    r2 = replace(r1, pin=replace(r1.pin, comment_id=43))
    state.pin(r1, NOW)
    state.pin(r2, NOW)
    blocked(lambda: PostgresOwnerStateReference(lambda: connect(ADMIN)).pin(r1, NOW))
    with connect() as db:
        blocked(lambda: db.execute("DELETE FROM qa_owner_ledger.receipt"), psycopg.errors.InsufficientPrivilege)
        blocked(lambda: db.execute("CREATE TEMP TABLE forbidden (id int)"), psycopg.errors.InsufficientPrivilege)
        blocked(lambda: db.execute("CREATE SCHEMA forbidden"), psycopg.errors.InsufficientPrivilege)
        blocked(lambda: db.execute("CREATE TABLE public.forbidden (id int)"), psycopg.errors.InsufficientPrivilege)
        blocked(
            lambda: db.execute("CREATE TABLE qa_owner_ledger.forbidden (id int)"), psycopg.errors.InsufficientPrivilege
        )

    barrier = Barrier(2)

    def reserve_pair(pair):
        receipt, sha = pair
        barrier.wait(timeout=5)
        try:
            return receipt, state.reserve(receipt, sha, "merge", NOW, 10)
        except StateBlocked:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [result for result in pool.map(reserve_pair, [(r1, HEAD), (r2, "b" * 40)]) if result is not None]
    assert len(winners) == 1, "Cross-candidate reservation exclusion failed"
    receipt, lease = winners[0]
    loser = r2 if receipt == r1 else r1
    with connect() as db:
        assert (
            db.execute("SELECT attempts FROM qa_owner_ledger.receipt WHERE id=%s", (loser.pin.comment_id,)).fetchone()[
                "attempts"
            ]
            == 0
        )
    try:
        with state._transaction() as tx:
            tx.execute("UPDATE receipt SET attempts=? WHERE id=?", (99, loser.pin.comment_id))
            raise RuntimeError("intentional rollback")
    except RuntimeError as exc:
        assert str(exc) == "intentional rollback"
    with connect() as db:
        assert (
            db.execute("SELECT attempts FROM qa_owner_ledger.receipt WHERE id=%s", (loser.pin.comment_id,)).fetchone()[
                "attempts"
            ]
            == 0
        )

    state.claim(receipt, lease, NOW)
    state.mark_ambiguous(lease, NOW)
    later = NOW + timedelta(seconds=11)
    blocked(lambda: state.release_expired(lease, later))
    blocked(lambda: PostgresOwnerStateReference(connect).reconcile(lease, later))
    blocked(lambda: state.reserve(loser, "b" * 40, "merge", later, 10))
    state.reconcile(lease, later)  # Explicitly synthetic terminal observer.
    assert state.reserve(receipt, lease.candidate_sha, "merge", later, 10).attempt == 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    args = parser.parse_args()
    with disposable_cluster(args.postgres_bin) as connect:
        exercise(connect)
    print("Disposable PostgreSQL rehearsal PASS; terminal observer synthetic; no protected activation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
