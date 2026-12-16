"""Text of the "now" timestamps routes generate (roadmap P2-7).

The routes now take "now" from app.core.timeutil.utc_now() (aware UTC) instead
of datetime.utcnow() (naive). The JSON text must stay exactly what it was:
naive ISO 8601 (no offset) where the route sent ``isoformat()`` of a naive
value, and naive ISO 8601 plus a literal ``Z`` where it appended one.
"""

import re
from datetime import datetime, timedelta, timezone

from app.core.timeutil import to_aware
from domains.fintech.factories import AccountFactory, TransferFactory
from tests.conftest import auth_headers

NAIVE_TEXT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?$")
NAIVE_Z_TEXT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?Z$")


def _is_now(text: str) -> bool:
    value = to_aware(datetime.fromisoformat(text.removesuffix("Z")))
    return abs(datetime.now(timezone.utc) - value) < timedelta(minutes=1)


def test_quality_gate_override_audit_timestamp_is_naive_utc_text(client):
    response = client.post(
        "/quality-gate/override",
        json={"override_reason": "Emergency hotfix approval"},
        headers=auth_headers("release@qahub.io"),
    )
    assert response.status_code == 200, response.text
    stamp = response.json()["audit_timestamp"]
    assert NAIVE_TEXT.match(stamp), stamp
    assert _is_now(stamp)


def test_swift_receipt_timestamp_is_naive_utc_text_with_z(client):
    pain001 = TransferFactory.build_iso20022_pain001(
        AccountFactory.build(index=60), AccountFactory.build(index=61), amount=125.0
    )
    response = client.post("/fintech/transfers/swift", headers=auth_headers("qa@qahub.io"), json=pain001.model_dump())
    assert response.status_code == 201, response.text
    stamp = response.json()["timestamp"]
    assert NAIVE_Z_TEXT.match(stamp), stamp
    assert _is_now(stamp)
