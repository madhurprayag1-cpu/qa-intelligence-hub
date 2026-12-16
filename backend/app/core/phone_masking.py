"""One rule for stored phone numbers: keep only the last four digits.

The rule is ``HIPAAMasker.mask_phone`` (``***-***-NNNN``), the same one the
healthcare patient write path uses. This module adds what the other write
paths and ``scripts/db/mask_stored_phones.py`` need on top of it: whether a
value is already masked, which dictionary keys hold a phone number, and a
helper that masks those keys in a free-form JSON object.

Not for identifiers the domain needs in full, such as a telecom MSISDN.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from domains.healthcare.models import HIPAAMasker

MASKED_PHONE = re.compile(r"\*\*\*-\*\*\*-\d{4}")

# FHIR ContactPoint systems whose value is a phone number.
PHONE_CONTACT_SYSTEMS = frozenset({"phone", "sms", "fax", "pager"})

# Free-form JSON keys (lower case) that hold a phone number.
_PHONE_KEY_PARTS = ("phone", "mobile", "fax")
_PHONE_KEYS_EXACT = frozenset({"tel", "cell", "sms", "pager"})


def mask_phone(value: str | None) -> str:
    """The stored form of a phone number (``***-***-NNNN``)."""
    return HIPAAMasker.mask_phone(value)


def is_masked_phone(value: Any) -> bool:
    return isinstance(value, str) and MASKED_PHONE.fullmatch(value) is not None


def needs_masking(value: Any) -> bool:
    """True for a non-empty string that is not in the masked form yet."""
    return isinstance(value, str) and value.strip() != "" and not is_masked_phone(value)


def is_phone_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    name = key.strip().lower()
    return name in _PHONE_KEYS_EXACT or any(part in name for part in _PHONE_KEY_PARTS)


def unmasked_phone_keys(data: Any) -> list[str]:
    """Phone keys of a JSON object whose value still needs masking."""
    if not isinstance(data, Mapping):
        return []
    return [k for k, v in data.items() if is_phone_key(k) and needs_masking(v)]


def mask_phone_fields(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """A copy of ``data`` with every phone key's value masked; other keys unchanged."""
    if not data:
        return {}
    return {k: mask_phone(v) if is_phone_key(k) and needs_masking(v) else v for k, v in data.items()}
