"""E-commerce data integrity and ownership (roadmap P1-1, P1-2, P1-3, P2-1; gap review M3).

* P1-1: no fail-open fallbacks. A caller with no orders gets [], a database
  failure gets 503 (never every user's orders, never a 201 after a rollback).
* P1-2: only the order's owner (or admin/staff) can read it, change its status
  or refund it; everyone else gets 404. Bodies are typed (422 on bad input).
* P1-3: stock is decremented with a guarded UPDATE, so the database never goes
  below zero (DEF-EC-001 shows negative stock in the API only); order and
  refund IDs do not repeat after a cold start.
* P2-1: each X-Simulate-Defect value turns on exactly its own registry defect.
* M3: list endpoints are paginated (limit default 50, max 200, offset).
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.core.auth import User
from app.db.database import get_db
from app.main import app
from app.models.ecommerce import EcomOrderModel, EcomProductModel, EcomReturnModel
from app.routers import ecommerce as ecommerce_router
from domains.ecommerce.defects import ECOMMERCE_DEFECT_REGISTRY, EcommerceDefectType
from tests.conftest import auth_headers, auth_headers_for_user

OWNER = auth_headers("passenger@qahub.io")  # demo passenger, id 101
ADMIN = auth_headers("admin@qahub.io")
QA = auth_headers("qa@qahub.io")
OTHER = auth_headers_for_user(
    User(id=9301, email="other.shopper@example.test", name="Other Shopper", role="passenger")
)


def _db():
    """A session from whatever get_db the app uses in this run (SQLite or Postgres)."""
    gen = app.dependency_overrides.get(get_db, get_db)()
    return gen, next(gen)


def _product(client, stock: int = 20, price: float = 10.0) -> dict[str, Any]:
    product = {
        "sku": f"SKU-T-{uuid.uuid4().hex[:10].upper()}",
        "name": "Integrity Test Widget",
        "category": "ELECTRONICS",
        "price": price,
        "stock_quantity": stock,
        "weight_kg": 0.5,
        "is_active": True,
    }
    resp = client.post("/ecommerce/products", json=product, headers=ADMIN)
    assert resp.status_code == 201, resp.text
    return product


def _checkout(client, product: dict[str, Any], quantity: int = 1, headers=OWNER, defect: str | None = None):
    hdrs = dict(headers)
    if defect:
        hdrs["X-Simulate-Defect"] = defect
    return client.post(
        "/ecommerce/checkout",
        headers=hdrs,
        json={
            "customer_id": "CUST-INTEGRITY",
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


def _order(client, headers=OWNER) -> str:
    resp = _checkout(client, _product(client), headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["order_id"]


def _db_stock(sku: str) -> int:
    gen, db = _db()
    try:
        return db.get(EcomProductModel, sku).stock_quantity
    finally:
        gen.close()


class _FailingSession:
    """Stands in for a session whose database is down."""

    def _fail(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database is down"))

    query = execute = get = add = flush = commit = _fail

    def rollback(self):
        return None

    def close(self):
        return None


@pytest.fixture
def database_down():
    previous = app.dependency_overrides.get(get_db)

    def _failing_db():
        yield _FailingSession()

    app.dependency_overrides[get_db] = _failing_db
    try:
        yield
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


# --------------------------------------------------------------------------
# P1-1: no fail-open fallbacks
# --------------------------------------------------------------------------

@pytest.mark.requirement("REQ-EC-AUTHZ-001")
def test_list_orders_for_a_user_without_orders_is_empty(client):
    _order(client)  # someone else's order exists
    newcomer = User(
        id=100_000 + uuid.uuid4().int % 900_000, email="new.shopper@example.test", name="New Shopper", role="passenger"
    )
    resp = client.get("/ecommerce/orders", headers=auth_headers_for_user(newcomer))
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.requirement("REQ-EC-AUTHZ-001")
def test_list_orders_returns_only_the_callers_orders(client):
    other_order = _order(client, headers=OTHER)
    own_order = _order(client)
    owned = {o["order_id"] for o in client.get("/ecommerce/orders", headers=OTHER).json()}
    assert other_order in owned
    assert own_order not in owned


@pytest.mark.requirement("REQ-EC-DURABLE-001")
def test_list_orders_database_failure_is_503_not_every_order(client, database_down):
    resp = client.get("/ecommerce/orders", headers=OWNER)
    assert resp.status_code == 503
    assert "unavailable" in resp.json()["detail"]


@pytest.mark.requirement("REQ-EC-DURABLE-001")
def test_checkout_database_failure_is_503_and_leaves_no_order(client):
    product = _product(client, stock=5)
    before = set(ecommerce_router._ORDER_STORE)
    previous = app.dependency_overrides.get(get_db)

    def _failing_db():
        yield _FailingSession()

    app.dependency_overrides[get_db] = _failing_db
    try:
        resp = _checkout(client, product)
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
    assert resp.status_code == 503
    assert set(ecommerce_router._ORDER_STORE) == before
    assert ecommerce_router._PRODUCT_STORE[product["sku"]].stock_quantity == 5
    assert _db_stock(product["sku"]) == 5


@pytest.mark.requirement("REQ-EC-DURABLE-001")
def test_refund_database_failure_is_503(client, database_down):
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": "RMA-DB-DOWN", "order_id": "ORD-EC-ANY", "amount": 5.0},
    )
    assert resp.status_code == 503


# --------------------------------------------------------------------------
# P1-2: ownership on every order read and write, typed bodies
# --------------------------------------------------------------------------

@pytest.mark.parametrize("caller", [OTHER, QA], ids=["other_passenger", "qa_engineer"])
@pytest.mark.requirement("REQ-EC-AUTHZ-001")
def test_non_owner_cannot_read_update_or_refund_an_order(client, caller):
    order_id = _order(client)
    not_found = {"detail": f"Order {order_id} not found."}

    read = client.get(f"/ecommerce/orders/{order_id}", headers=caller)
    assert (read.status_code, read.json()) == (404, not_found)

    update = client.put(f"/ecommerce/orders/{order_id}/status", headers=caller, json={"status": "PROCESSING"})
    assert (update.status_code, update.json()) == (404, not_found)

    return_id = f"RMA-{uuid.uuid4().hex[:12]}"
    refund = client.post(
        "/ecommerce/refunds",
        headers=caller,
        json={"return_id": return_id, "order_id": order_id, "amount": 5.0},
    )
    assert (refund.status_code, refund.json()) == (404, not_found)

    gen, db = _db()
    try:
        assert db.get(EcomOrderModel, order_id).status == "PAYMENT_AUTHORIZED"
        assert db.get(EcomReturnModel, return_id) is None
    finally:
        gen.close()
    assert return_id not in ecommerce_router._REFUND_STORE


@pytest.mark.requirement("REQ-EC-AUTHZ-001")
def test_owner_and_admin_can_act_on_the_order(client):
    order_id = _order(client)
    assert client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).status_code == 200
    assert client.get(f"/ecommerce/orders/{order_id}", headers=ADMIN).status_code == 200
    resp = client.put(f"/ecommerce/orders/{order_id}/status", headers=ADMIN, json={"status": "PROCESSING"})
    assert resp.status_code == 200
    assert resp.json()["new_status"] == "PROCESSING"
    refund = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": f"RMA-{uuid.uuid4().hex[:12]}", "order_id": order_id, "amount": 5.0},
    )
    assert refund.status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {"return_id": "RMA-X", "order_id": "ORD-EC-X", "amount": 0},
        {"return_id": "RMA-X", "order_id": "ORD-EC-X", "amount": -5},
        {"return_id": "RMA-X", "order_id": "ORD-EC-X"},
        {"return_id": "", "order_id": "ORD-EC-X", "amount": 5},
        {"return_id": "RMA-X", "order_id": "ORD-EC-X", "amount": 5, "quantity": 0},
        {"return_id": "R" * 33, "order_id": "ORD-EC-X", "amount": 5},
    ],
)
@pytest.mark.requirement("REQ-EC-REFUND-001")
def test_refund_body_is_validated(client, body):
    resp = client.post("/ecommerce/refunds", headers=OWNER, json=body)
    assert resp.status_code == 422


@pytest.mark.requirement("REQ-EC-FSM-001")
def test_status_body_is_validated(client):
    order_id = _order(client)
    resp = client.put(f"/ecommerce/orders/{order_id}/status", headers=OWNER, json={})
    assert resp.status_code == 422


# --------------------------------------------------------------------------
# P1-3: guarded stock decrement and IDs that survive a cold start
# --------------------------------------------------------------------------

@pytest.mark.requirement("REQ-EC-STOCK-001")
def test_checkout_cannot_oversell_stock_sold_elsewhere(client):
    """Memory says 5 in stock, the database (another instance sold 4) says 1."""
    product = _product(client, stock=5)
    gen, db = _db()
    try:
        db.get(EcomProductModel, product["sku"]).stock_quantity = 1
        db.commit()
    finally:
        gen.close()

    resp = _checkout(client, product, quantity=3)
    assert resp.status_code == 409
    assert resp.json()["detail"] == f"Insufficient inventory for {product['sku']}: requested 3, available 1"
    assert _db_stock(product["sku"]) == 1


@pytest.mark.requirement("REQ-EC-STOCK-001")
def test_sequential_checkouts_stop_at_zero_stock(client):
    product = _product(client, stock=2)
    results = [_checkout(client, product).status_code for _ in range(3)]
    assert results == [201, 201, 409]
    assert _db_stock(product["sku"]) == 0


@pytest.mark.requirement("REQ-EC-STOCK-001", "REQ-EC-DEFECT-001")
def test_oversell_defect_shows_negative_stock_but_stores_zero(client):
    """DEF-EC-001 is still visible in the API; the database keeps stock >= 0 (S4 CHECK)."""
    product = _product(client, stock=1)
    resp = _checkout(client, product, quantity=3, defect="DEF-EC-001")
    assert resp.status_code == 201
    catalog = client.get("/ecommerce/products", params={"limit": 200}).json()
    assert next(p for p in catalog if p["sku"] == product["sku"])["stock_quantity"] == -2
    assert _db_stock(product["sku"]) == 0
    # A normal checkout afterwards sees the real (empty) stock.
    again = _checkout(client, product, quantity=1)
    assert again.status_code == 409
    assert again.json()["detail"] == f"Insufficient inventory for {product['sku']}: requested 1, available 0"


@pytest.mark.requirement("REQ-EC-DURABLE-001")
def test_order_ids_do_not_repeat_after_a_cold_start(client):
    first = _order(client)
    ecommerce_router._ORDER_STORE.clear()  # what a new serverless instance starts with
    second = _order(client, headers=OTHER)
    assert first != second

    gen, db = _db()
    try:
        assert db.get(EcomOrderModel, first).owner_user_id == 101
        assert db.get(EcomOrderModel, second).owner_user_id == 9301
    finally:
        gen.close()
    assert client.get(f"/ecommerce/orders/{second}", headers=OTHER).status_code == 200


@pytest.mark.requirement("REQ-EC-REFUND-001")
def test_refund_idempotency_survives_a_cold_start(client):
    order_id = _order(client)
    body = {"return_id": f"RMA-{uuid.uuid4().hex[:12]}", "order_id": order_id, "amount": 5.0}
    assert client.post("/ecommerce/refunds", headers=OWNER, json=body).status_code == 201
    ecommerce_router._REFUND_STORE.clear()
    resp = client.post("/ecommerce/refunds", headers=OWNER, json=body)
    assert resp.status_code == 409


# --------------------------------------------------------------------------
# P2-1: one header turns on exactly one defect
# --------------------------------------------------------------------------

@pytest.mark.parametrize("value", sorted(ECOMMERCE_DEFECT_REGISTRY))
@pytest.mark.requirement("REQ-EC-DEFECT-001")
def test_resolve_defect_accepts_registry_ids(value):
    assert ecommerce_router.resolve_defect(value) is EcommerceDefectType(value)


@pytest.mark.parametrize("member", list(EcommerceDefectType), ids=lambda m: m.name)
@pytest.mark.requirement("REQ-EC-DEFECT-001")
def test_resolve_defect_accepts_the_registry_member_name(member):
    assert ecommerce_router.resolve_defect(member.name) is member


@pytest.mark.parametrize(
    "value",
    [None, "", "DEF-EC-007", "ORDER_STATE_MACHINE_CORRUPTION", "DUPLICATE_REFUND_RACE", "DEF-FT-001", "def-ec-004"],
)
@pytest.mark.requirement("REQ-EC-DEFECT-001")
def test_resolve_defect_rejects_values_outside_the_registry(value):
    assert ecommerce_router.resolve_defect(value) is None


@pytest.mark.requirement("REQ-EC-FSM-001", "REQ-EC-DEFECT-001")
def test_refund_double_credit_id_does_not_bypass_the_order_state_machine(client):
    order_id = _order(client)
    resp = client.put(
        f"/ecommerce/orders/{order_id}/status",
        headers={**OWNER, "X-Simulate-Defect": "DEF-EC-006"},
        json={"status": "DELIVERED"},
    )
    assert resp.status_code == 422


@pytest.mark.requirement("REQ-EC-REFUND-001", "REQ-EC-DEFECT-001")
def test_order_state_desync_id_does_not_allow_a_double_refund(client):
    order_id = _order(client)
    body = {"return_id": f"RMA-{uuid.uuid4().hex[:12]}", "order_id": order_id, "amount": 5.0}
    assert client.post("/ecommerce/refunds", headers=OWNER, json=body).status_code == 201
    resp = client.post("/ecommerce/refunds", headers={**OWNER, "X-Simulate-Defect": "DEF-EC-004"}, json=body)
    assert resp.status_code == 409


@pytest.mark.requirement("REQ-EC-DEFECT-001")
def test_unknown_defect_header_is_not_echoed_or_injected(client):
    product = _product(client, stock=1)
    resp = _checkout(client, product, quantity=3, defect="NOT-A-DEFECT")
    assert resp.status_code == 409


# --------------------------------------------------------------------------
# M3: pagination
# --------------------------------------------------------------------------

@pytest.mark.requirement("REQ-EC-CATALOG-001")
def test_products_are_paginated(client):
    everything = client.get("/ecommerce/products", params={"limit": 200}).json()
    assert len(everything) >= 3
    page = client.get("/ecommerce/products", params={"limit": 2, "offset": 1}).json()
    assert [p["sku"] for p in page] == [p["sku"] for p in everything[1:3]]


def test_orders_are_paginated(client):
    for _ in range(3):
        _order(client, headers=OTHER)
    everything = client.get("/ecommerce/orders", headers=OTHER, params={"limit": 200}).json()
    page = client.get("/ecommerce/orders", headers=OTHER, params={"limit": 2, "offset": 1}).json()
    assert len(page) == 2
    assert [o["order_id"] for o in page] == [o["order_id"] for o in everything[1:3]]


@pytest.mark.parametrize("path", ["/ecommerce/products", "/ecommerce/orders"])
@pytest.mark.parametrize("params", [{"limit": 201}, {"limit": 0}, {"offset": -1}])
@pytest.mark.requirement("REQ-EC-CATALOG-001")
def test_page_size_is_bounded(client, path, params):
    assert client.get(path, headers=OWNER, params=params).status_code == 422


@pytest.mark.requirement("REQ-EC-CATALOG-001")
def test_default_page_size_is_50():
    assert ecommerce_router.DEFAULT_PAGE_SIZE == 50
    assert ecommerce_router.MAX_PAGE_SIZE == 200
