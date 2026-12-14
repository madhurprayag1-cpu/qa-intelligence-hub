"""N6: /.well-known/security.txt (RFC 9116) is present and valid.

Vite copies frontend/public/ into the build output, so the file is served at
/.well-known/security.txt. This test fails once Expires has passed, which is
the reminder to renew it (RFC 9116 recommends less than a year ahead).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SECURITY_TXT = REPO_ROOT / "frontend" / "public" / ".well-known" / "security.txt"
REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub"


def _fields(text: str) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition(":")
        assert sep, f"not a 'Field: value' line: {line!r}"
        fields.setdefault(name.strip().lower(), []).append(value.strip())
    return fields


def _parse_expires(value: str) -> datetime:
    expires = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert expires.tzinfo is not None, "Expires must carry a time zone (RFC 3339)"
    return expires


def test_security_txt_has_required_fields():
    fields = _fields(SECURITY_TXT.read_text(encoding="utf-8"))

    assert fields.get("contact"), "Contact is required"
    assert all(c.startswith(("https://", "mailto:")) for c in fields["contact"])
    assert f"{REPO_URL}/security/advisories/new" in fields["contact"]

    assert len(fields.get("expires", [])) == 1, "Expires must appear exactly once"
    assert fields.get("policy") == [f"{REPO_URL}/blob/main/SECURITY.md"]
    assert fields.get("preferred-languages") == ["en"]
    for url in fields.get("canonical", []):
        assert url.startswith("https://") and url.endswith("/.well-known/security.txt")


def test_security_txt_is_not_expired_and_under_a_year_out():
    fields = _fields(SECURITY_TXT.read_text(encoding="utf-8"))
    expires = _parse_expires(fields["expires"][0])
    now = datetime.now(timezone.utc)
    assert expires > now, f"security.txt expired on {expires.isoformat()}; renew it"
    assert expires <= now + timedelta(days=366), "Expires should be at most a year ahead"


def test_field_parser_rejects_a_bad_expires():
    fields = _fields("Contact: mailto:a@example.com\nExpires: 2000-01-01T00:00:00Z\n")
    assert _parse_expires(fields["expires"][0]) < datetime.now(timezone.utc)
