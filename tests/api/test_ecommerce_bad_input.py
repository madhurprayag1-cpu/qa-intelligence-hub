"""Values PostgreSQL refuses are the client's mistake: 422, not 503 "storage unavailable".

A NUL character in a text, a page offset beyond 64 bits and a text longer than
its column all reach the database, which rejects them with a DataError. The
e-commerce router leaves that error to the app's handler (app.core.errors).
A real outage is still 503. The full suite runs on PostgreSQL (AGENTS.md); SQLite
accepts most of these values, so there the tests about them fail.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.exc import DataError, OperationalError

from app.core.errors import STORAGE_ERROR_MESSAGE
from app.db.database import get_db
from app.main import app
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
STORAGE_422 = {"detail": [{"loc": ["request"], "msg": STORAGE_ERROR_MESSAGE, "type": "value_error.storage"}]}


def _assert_storage_422(resp) -> None:
    assert resp.status_code == 422, resp.text
    assert resp.json() == STORAGE_422


def _line(client, **changes: Any) -> dict[str, Any]:
    product = next(p for p in client.get("/ecommerce/products").json() if p["is_active"] and p["stock_quantity"] > 0)
    return {"sku": product["sku"], "unit_price": product["price"], "quantity": 1, **changes}


def _checkout(client, line: dict[str, Any], **changes: Any):
    body = {"customer_id": "CUST-BAD-INPUT", "customer_email": "passenger@qahub.io", "items": [line], **changes}
    return client.post("/ecommerce/checkout", headers=OWNER, json=body)


def test_nul_in_a_cart_sku_is_422(client):
    line = {"sku": "SKU-\x00", "unit_price": 1.0, "quantity": 1}
    _assert_storage_422(client.post("/ecommerce/cart/validate", json={"items": [line]}))


def test_nul_in_a_checkout_sku_is_422(client):
    _assert_storage_422(_checkout(client, _line(client, sku="SKU-\x00")))


def test_a_customer_id_longer_than_its_column_is_422(client):
    _assert_storage_422(_checkout(client, _line(client), customer_id="C" * 65))


@pytest.mark.parametrize("field", ["return_id", "order_id", "sku", "reason"])
def test_nul_in_a_refund_text_is_422(client, field):
    line = _line(client)
    order_id = _checkout(client, line).json()["order_id"]
    body = {"return_id": f"RMA-{uuid.uuid4().hex[:12]}", "order_id": order_id, "amount": 1.0, field: "A\x00B"}
    _assert_storage_422(client.post("/ecommerce/refunds", headers=OWNER, json=body))


@pytest.mark.parametrize("offset", [2**63, 10**30])
def test_an_offset_beyond_64_bits_is_422(client, offset):
    _assert_storage_422(client.get("/ecommerce/orders", headers=OWNER, params={"offset": offset}))


def test_the_largest_64_bit_offset_is_an_empty_page(client):
    resp = client.get("/ecommerce/orders", headers=OWNER, params={"offset": 2**63 - 1})
    assert (resp.status_code, resp.json()) == (200, [])


def test_the_offset_parameter_is_documented_as_before():
    (offset,) = [p for p in app.openapi()["paths"]["/ecommerce/orders"]["get"]["parameters"] if p["name"] == "offset"]
    assert offset["schema"] == {"type": "integer", "minimum": 0, "default": 0, "title": "Offset"}


@pytest.mark.parametrize("error,status", [(DataError, 422), (OperationalError, 503)])
def test_only_a_refused_value_is_422_an_outage_stays_503(client, monkeypatch, error, status):
    class _Session:
        def get(self, *args, **kwargs):
            raise error("SELECT 1", {}, Exception("driver error"))

        def rollback(self):
            return None

    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: _Session())
    line = {"sku": "SKU-ECOM-1001", "unit_price": 1.0, "quantity": 1}
    assert client.post("/ecommerce/cart/validate", json={"items": [line]}).status_code == status
