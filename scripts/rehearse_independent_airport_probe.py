"""Independent observer rehearsal; never a production release attestation."""

import argparse
import hashlib
import http.client
import json
import re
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
        connection.request("GET", "/airports", headers={"Connection": "close"})
        with connection.getresponse() as response:
            types = response.headers.get_all("Content-Type", [])
            lengths = response.headers.get_all("Content-Length", [])
            if (
                response.status != 200
                or response.headers.defects
                or len(types) != 1
                or not re.fullmatch(r'application/json(?:[ \t]*;[ \t]*charset=(?:utf-8|"utf-8"))?', types[0], re.I)
                or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                or response.headers.get_all("Transfer-Encoding")
                or response.headers.get_all("Content-Encoding")
            ):
                raise ValueError("unsupported or ambiguous HTTP response")
            length = int(lengths[0])
            if length > 8192 or response.fp is None:
                raise ValueError("invalid HTTP response length")
            # Read one extra byte from the bounded socket stream; http.client.read(n)
            # otherwise clamps to Content-Length and hides surplus bytes or short reads.
            # Requesting connection close means unknown/unterminated framing times out.
            raw = response.fp.read(length + 1)
            if len(raw) != length:
                raise ValueError("HTTP body length mismatch")
            return inspect_response(response.status, raw)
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
