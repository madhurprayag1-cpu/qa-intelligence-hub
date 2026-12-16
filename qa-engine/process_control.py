"""Bounded execution for Playwright and its browser/server subprocesses."""

import os
import signal
import subprocess
import tempfile
from collections.abc import Mapping, Sequence


_CLEANUP_SECONDS = 2


def _descendants(pid: int) -> set[int]:
    """Find descendants that may have launched in their own POSIX sessions."""
    try:
        snapshot = subprocess.run(
            ["ps", "-axo", "pid=,ppid="],
            capture_output=True,
            text=True,
            check=True,
            timeout=_CLEANUP_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    by_parent: dict[int, list[int]] = {}
    for line in snapshot.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2 and all(field.isdigit() for field in fields):
            child, parent = map(int, fields)
            by_parent.setdefault(parent, []).append(child)
    pending = [pid]
    found = {pid}
    while pending:
        children = set(by_parent.get(pending.pop(), [])) - found
        found.update(children)
        pending.extend(children)
    return found - {pid}


def _terminate_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_CLEANUP_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        # Playwright's own launchers can create additional process groups. Keep
        # track of those children before a parent exit can reparent them.
        detached: set[int] = set()
        for pid in _descendants(process.pid):
            try:
                if os.getpgid(pid) != process.pid:
                    detached.add(pid)
            except ProcessLookupError:
                pass
        try:
            os.killpg(process.pid, signal.SIGINT)
        except ProcessLookupError:
            pass
        for pid in detached:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            process.wait(timeout=_CLEANUP_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for pid in detached:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    if process.poll() is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=_CLEANUP_SECONDS)
    except subprocess.TimeoutExpired:
        # A stuck OS process must not make the caller wait indefinitely.
        pass


def run_with_process_tree_timeout(
    args: Sequence[str],
    *,
    cwd: str,
    timeout: float,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run without a shell and stop the isolated process tree on timeout."""
    isolation = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    )
    # Files, not pipes: an orphan inheriting stdout/stderr cannot prevent exit.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(args, cwd=cwd, env=env, stdout=stdout, stderr=stderr, **isolation)
        try:
            returncode = process.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            _terminate_tree(process)
            raise
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(
            args,
            returncode,
            stdout.read().decode("utf-8", errors="replace"),
            stderr.read().decode("utf-8", errors="replace"),
        )
