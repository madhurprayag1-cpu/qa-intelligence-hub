"""Independent observer rehearsal; never a production release attestation."""

import argparse
import hashlib
import http.client
import json
import sqlite3
from pathlib import Path

PRIOR_REVISION = "89d22bf491f51a2b15e92af2b82f955d87295c4f"
EXPECTED = [
    dict(id=2, code="AAA", name="Synthetic A", city="A", country="Test", timezone="UTC", active=True),
    dict(id=1, code="ZZZ", name="Synthetic Z", city="Z", country="Test", timezone="UTC", active=False),
]


def seed(path: Path) -> None:
    """Create a fresh synthetic DB from the prior-reviewed schema, not candidate imports."""
    if path.exists():
        raise ValueError("fixture must not exist")
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE airports (id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,"
            " city TEXT NOT NULL, country TEXT NOT NULL, timezone TEXT NOT NULL, active BOOLEAN NOT NULL,"
            " created_at DATETIME NOT NULL)"
        )
        # Deliberately reverse insertion order to exercise the prior contract's sort.
        for row in reversed(EXPECTED):
            db.execute("INSERT INTO airports VALUES (?,?,?,?,?,?,?,?)", (*row.values(), "2026-12-14 00:00:00"))


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def inspect_response(status: int, raw: bytes) -> dict[str, object]:
    matches = False
    try:
        if status == 200 and len(raw) <= 8192:
            actual = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
            matches = canonical(actual) == canonical(EXPECTED)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        pass
    return {
        "reference_revision": PRIOR_REVISION,
        "expected_sha256": hashlib.sha256(canonical(EXPECTED)).hexdigest(),
        "observed_body_sha256": hashlib.sha256(raw).hexdigest(),
        "observed_status": status,
        "matches": matches,
        "local_rehearsal_only": True,
        "producer_attested": False,
        "release_authorized": False,
    }


def probe(port: int) -> dict[str, object]:
    # Fixed loopback GET, no redirect or proxy/environment resolution.
    if not 1 <= port <= 65535:
        raise ValueError("invalid port")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/airports")
        response = connection.getresponse()
        return inspect_response(response.status, response.read(8193))
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--seed", type=Path)
    group.add_argument("--port", type=int)
    args = parser.parse_args()
    try:
        if args.seed is not None:
            seed(args.seed)
            return 0
        result = probe(args.port)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["matches"] else 1
    except (OSError, ValueError, sqlite3.Error, http.client.HTTPException):
        print("BLOCKED: fixture or observation unavailable")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
