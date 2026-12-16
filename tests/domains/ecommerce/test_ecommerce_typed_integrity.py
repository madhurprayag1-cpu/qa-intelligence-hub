"""E-commerce typed responses (roadmap P2-11) and data integrity (gap review S4).

* P2-11: every e-commerce route except GET /ecommerce/defects (shared defect
  scaffolding, typed with the other domains) declares a response_model, and the
  bytes clients receive are the ones the untyped route sent (same keys, order
  and JSON types).
* S4: payment transaction IDs are random UUIDs (a timestamp could repeat), a
  return names a catalog product (422 otherwise, nothing stored), and the
  database never stores negative stock.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.core.auth import User
from app.db.database import get_db
from app.main import app
from app.models.ecommerce import EcomOrderModel, EcomReturnModel
from app.routers import ecommerce as ecommerce_router
from app.schemas.ecommerce import CartValidateRequest
from domains.ecommerce.models import CartItem
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")  # demo passenger, id 101
ADMIN = auth_headers("admin@qahub.io")
OWNER_USER = User(id=101, email="passenger@qahub.io", name="Demo Passenger", role="passenger")

TYPED_ROUTES = [
    ("get", "/ecommerce/products", "200", "Product", True),
    ("post", "/ecommerce/products", "201", "Product", False),
    ("post", "/ecommerce/cart/validate", "200", "CartValidation", False),
    ("post", "/ecommerce/checkout", "201", "CheckoutResult", False),
    ("get", "/ecommerce/orders", "200", "EcommerceOrderSummary", True),
    ("put", "/ecommerce/orders/{order_id}/status", "200", "OrderStatusChange", False),
    ("post", "/ecommerce/refunds", "201", "RefundDisbursement", False),
]


def _db():
    gen = app.dependency_overrides.get(get_db, get_db)()
    return gen, next(gen)


def _legacy_body(raw) -> bytes:
    """The bytes FastAPI sent for ``raw`` while the route had no response_model."""
    return JSONResponse(jsonable_encoder(raw)).body


def _fake_request():
    return SimpleNamespace(headers={}, state=SimpleNamespace(), url=SimpleNamespace(path="/"))


def _product(client, stock: int = 20, price: float = 10.0) -> dict[str, Any]:
    product = {
        "sku": f"SKU-T-{uuid.uuid4().hex[:10].upper()}",
        "name": "Typed Integrity Widget",
        "category": "ELECTRONICS",
        "price": price,
        "stock_quantity": stock,
        "weight_kg": 0.5,
        "is_active": True,
    }
    assert client.post("/ecommerce/products", json=product, headers=ADMIN).status_code == 201
    return product


def _checkout(client, product: dict[str, Any], quantity: int = 1):
    return client.post(
        "/ecommerce/checkout",
        headers=OWNER,
        json={
            "customer_id": "CUST-TYPED",
            "customer_email": "passenger@qahub.io",
            "items": [
                {
                    "sku": product["sku"],
                    "product_name": product["name"],
                    "unit_price": product["price"],
                    "quantity": quantity,
                }
            ],
        },
    )


def _order(client) -> tuple[str, dict[str, Any]]:
    product = _product(client)
    resp = _checkout(client, product)
    assert resp.status_code == 201, resp.text
    return resp.json()["order_id"], product


# --------------------------------------------------------------------------
# P2-11: response models in OpenAPI
# --------------------------------------------------------------------------


def _success_schema(spec, method, path, status):
    return spec["paths"][path][method]["responses"][status]["content"]["application/json"]["schema"]


@pytest.mark.parametrize("method,path,status,component,is_list", TYPED_ROUTES)
def test_route_success_response_references_its_model(method, path, status, component, is_list):
    schema = _success_schema(app.openapi(), method, path, status)
    holder = schema["items"] if is_list else schema
    assert holder.get("$ref") == f"#/components/schemas/{component}", schema


def test_order_detail_declares_the_shared_keys_and_stays_open():
    """Its two shapes (full order / database record) differ after the first three keys."""
    schema = _success_schema(app.openapi(), "get", "/ecommerce/orders/{order_id}", "200")
    assert schema == {"$ref": "#/components/schemas/EcommerceOrderDetail"}
    component = app.openapi()["components"]["schemas"]["EcommerceOrderDetail"]
    assert list(component["properties"]) == ["order_id", "customer_id", "customer_email"]
    assert component["additionalProperties"] is True


def test_order_lines_are_typed_as_the_line_checkout_stores(client):
    """GET /ecommerce/orders types each line with the keys CartItem.model_dump() writes, in that order."""
    component = app.openapi()["components"]["schemas"]
    items = component["EcommerceOrderSummary"]["properties"]["items"]
    assert items["items"] == {"$ref": "#/components/schemas/EcommerceOrderLine"}
    line = component["EcommerceOrderLine"]
    stored_keys = list(CartItem(sku="SKU-X", unit_price=1.0, quantity=1).model_dump())
    assert list(line["properties"]) == stored_keys
    assert sorted(line["required"]) == sorted(stored_keys)

    order_id, product = _order(client)
    listed = client.get("/ecommerce/orders", headers=OWNER, params={"limit": 200})
    assert listed.status_code == 200
    row = next(o for o in listed.json() if o["order_id"] == order_id)
    assert row["items"] == [
        {"sku": product["sku"], "product_name": product["name"], "unit_price": product["price"], "quantity": 1}
    ]


def test_every_ecommerce_route_is_typed_or_the_listed_exception():
    spec = app.openapi()
    untyped = []
    for path, item in spec["paths"].items():
        if not path.startswith("/ecommerce/"):
            continue
        for method, operation in item.items():
            ok = next(code for code in operation["responses"] if code.startswith("2"))
            schema = operation["responses"][ok]["content"]["application/json"]["schema"]
            target = schema.get("items", schema)
            if "$ref" not in target:
                untyped.append((method, path))
    # The defect registry list belongs to the shared domain-scaffolding change.
    assert set(untyped) <= {("get", "/ecommerce/defects")}, untyped


# --------------------------------------------------------------------------
# P2-11: same bytes as before typing
# --------------------------------------------------------------------------


def test_cart_validate_bytes_unchanged(client, db_session):
    payload = {
        "items": [{"sku": "SKU-ECOM-1001", "name": "Headphones", "unit_price": 149.99, "quantity": 2}],
        "shipping_tier": "EXPEDITED",
        "promo_code": "SUMMER20",
    }
    response = client.post("/ecommerce/cart/validate", json=payload)
    assert response.status_code == 200
    # The handler takes a typed body since P1-2; what it returns must serialise to the same bytes.
    raw = ecommerce_router.validate_cart(
        CartValidateRequest.model_validate(payload), request=None, db=db_session, x_simulate_defect=None
    )
    assert response.content == _legacy_body(raw)


def test_checkout_status_and_refund_bytes_unchanged(client):
    product = _product(client)
    checkout = _checkout(client, product)
    assert checkout.status_code == 201
    body = checkout.json()
    assert list(body) == ["order_id", "status", "total_amount", "payment_authorized", "defect_injected"]
    expected = {
        "order_id": body["order_id"],
        "status": "PAYMENT_AUTHORIZED",
        "total_amount": body["total_amount"],
        "payment_authorized": True,
        "defect_injected": None,
    }
    assert checkout.content == _legacy_body(expected)
    order_id = body["order_id"]

    change = client.put(f"/ecommerce/orders/{order_id}/status", headers=OWNER, json={"status": "PROCESSING"})
    assert change.status_code == 200
    assert change.content == _legacy_body(
        {
            "order_id": order_id,
            "previous_status": "PAYMENT_AUTHORIZED",
            "new_status": "PROCESSING",
            "state_desync_injected": False,
        }
    )

    refund = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": f"RMA-{uuid.uuid4().hex[:12]}", "order_id": order_id, "amount": 5.0},
    )
    assert refund.status_code == 201
    body = refund.json()
    assert list(body) == ["refund_id", "return_id", "order_id", "disbursed_amount", "processed_at", "duplicate_credit"]
    assert refund.content == _legacy_body({**body, "disbursed_amount": 5.0})


def test_order_reads_bytes_unchanged(client):
    order_id, _product_used = _order(client)
    gen, db = _db()
    try:
        listed = client.get("/ecommerce/orders", headers=OWNER, params={"limit": 200})
        assert listed.status_code == 200
        raw = ecommerce_router.list_orders(_fake_request(), 200, 0, OWNER_USER, db)
        assert any(o["order_id"] == order_id for o in raw)
        assert listed.content == _legacy_body(raw)

        # The instance that created the order answers the full Order ...
        detail = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER)
        assert detail.status_code == 200
        assert "payment_transaction_id" in detail.json()
        assert detail.content == _legacy_body(ecommerce_router.get_order(order_id, _fake_request(), OWNER_USER, db))

        # ... any other instance answers the database record.
        ecommerce_router._ORDER_STORE.pop(order_id)
        detail = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER)
        assert detail.status_code == 200
        assert list(detail.json()) == [
            "order_id",
            "customer_id",
            "customer_email",
            "status",
            "total_amount",
            "items",
            "owner_user_id",
            "created_at",
        ]
        assert detail.content == _legacy_body(ecommerce_router.get_order(order_id, _fake_request(), OWNER_USER, db))
    finally:
        gen.close()


# --------------------------------------------------------------------------
# S4: collision-free transaction IDs
# --------------------------------------------------------------------------


def _transaction_id(order_id: str) -> str:
    gen, db = _db()
    try:
        return db.get(EcomOrderModel, order_id).payment_transaction_id
    finally:
        gen.close()


def test_checkouts_at_the_same_instant_get_distinct_transaction_ids(client, monkeypatch):
    frozen = datetime(2026, 12, 15, 9, 0, 0, tzinfo=timezone.utc)
    # The router's clock (app.core.timeutil.utc_now since roadmap P2-7).
    monkeypatch.setattr(ecommerce_router, "utc_now", lambda: frozen)
    product = _product(client)
    first, second = _checkout(client, product), _checkout(client, product)
    assert (first.status_code, second.status_code) == (201, 201), (first.text, second.text)
    txns = [_transaction_id(r.json()["order_id"]) for r in (first, second)]
    assert txns[0] != txns[1]
    assert all(re.fullmatch(r"TXN-EC-[0-9A-F]{32}", t) for t in txns), txns


# --------------------------------------------------------------------------
# S4: a return names a catalog product
# --------------------------------------------------------------------------


def _stored_return(return_id: str):
    gen, db = _db()
    try:
        return db.get(EcomReturnModel, return_id)
    finally:
        gen.close()


def test_refund_with_an_unknown_sku_is_422_and_stores_nothing(client):
    order_id, _ = _order(client)
    return_id = f"RMA-{uuid.uuid4().hex[:12]}"
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": return_id, "order_id": order_id, "amount": 5.0, "sku": "SKU-NOT-SOLD"},
    )
    assert resp.status_code == 422
    (error,) = resp.json()["detail"]
    assert error["loc"] == ["body", "sku"] and error["msg"] == "Product SKU-NOT-SOLD not found."
    assert _stored_return(return_id) is None
    assert return_id not in ecommerce_router._REFUND_STORE


def test_refund_without_sku_records_the_orders_first_product(client):
    order_id, product = _order(client)
    return_id = f"RMA-{uuid.uuid4().hex[:12]}"
    resp = client.post(
        "/ecommerce/refunds", headers=OWNER, json={"return_id": return_id, "order_id": order_id, "amount": 5.0}
    )
    assert resp.status_code == 201, resp.text
    assert _stored_return(return_id).sku == product["sku"]


def test_refund_of_a_catalog_product_without_a_database_row_creates_the_row(client):
    """A seeded catalog SKU may have no database row yet (rows are created lazily)."""
    order_id, _ = _order(client)
    seeded = next(iter(ecommerce_router._PRODUCT_STORE))
    return_id = f"RMA-{uuid.uuid4().hex[:12]}"
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": return_id, "order_id": order_id, "amount": 5.0, "sku": seeded},
    )
    assert resp.status_code == 201, resp.text
    assert _stored_return(return_id).sku == seeded
