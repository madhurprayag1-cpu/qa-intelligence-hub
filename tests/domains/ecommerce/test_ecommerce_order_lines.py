"""Checkout writes ``ecommerce_order_lines`` next to the JSON lines (gap review S4).

* every line of a successful checkout is a row, in the same transaction, equal
  to the JSON line (sku, name, price, quantity) and numbered from 1;
* the JSON column is still written, unchanged, and order reads (which use the
  rows since the reads change, with the JSON as fallback) return the same lines;
* a checkout that fails (409 shortage) writes no order and no line;
* deleting an order deletes its lines (ON DELETE CASCADE), and the domain
  reset only clears in-memory stores, never database orders or lines.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text

from app.models.ecommerce import EcomOrderLineModel, EcomOrderModel
from app.routers import ecommerce as ecommerce_router
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
ADMIN = auth_headers("admin@qahub.io")


def _product(client, price: float, stock: int = 20) -> dict[str, Any]:
    product = {
        "sku": f"SKU-OL-{uuid.uuid4().hex[:10].upper()}",
        "name": f"Order Line Widget {price}",
        "category": "ELECTRONICS",
        "price": price,
        "stock_quantity": stock,
        "weight_kg": 0.5,
        "is_active": True,
    }
    assert client.post("/ecommerce/products", json=product, headers=ADMIN).status_code == 201
    return product


def _checkout(client, lines: list[tuple[dict[str, Any], int]]):
    return client.post(
        "/ecommerce/checkout",
        headers=OWNER,
        json={
            "customer_id": "CUST-LINES",
            "customer_email": "passenger@qahub.io",
            "items": [
                {"sku": p["sku"], "product_name": p["name"], "unit_price": p["price"], "quantity": q} for p, q in lines
            ],
        },
    )


def _lines(db, order_id: str) -> list[EcomOrderLineModel]:
    db.expire_all()
    return list(
        db.scalars(
            select(EcomOrderLineModel)
            .where(EcomOrderLineModel.order_id == order_id)
            .order_by(EcomOrderLineModel.line_no)
        )
    )


def test_checkout_writes_one_row_per_line_equal_to_the_json(client, db_session):
    first, second = _product(client, 19.99), _product(client, 5.0)
    resp = _checkout(client, [(first, 2), (second, 3)])
    assert resp.status_code == 201, resp.text
    order_id = resp.json()["order_id"]

    order = db_session.get(EcomOrderModel, order_id)
    rows = _lines(db_session, order_id)
    assert [r.line_no for r in rows] == [1, 2]
    as_json = [
        {"sku": r.sku, "product_name": r.product_name, "unit_price": float(r.unit_price), "quantity": r.quantity}
        for r in rows
    ]
    assert as_json == order.items  # the JSON column is still written, unchanged
    assert [Decimal(str(r.unit_price)) for r in rows] == [Decimal("19.99"), Decimal("5.0")]
    assert order.items == [
        {"sku": first["sku"], "product_name": first["name"], "unit_price": 19.99, "quantity": 2},
        {"sku": second["sku"], "product_name": second["name"], "unit_price": 5.0, "quantity": 3},
    ]


def test_order_reads_return_the_stored_lines(client, db_session):
    """Reads use ecommerce_order_lines; for a new order they equal the JSON checkout also wrote."""
    product = _product(client, 12.5)
    order_id = _checkout(client, [(product, 1)]).json()["order_id"]
    ecommerce_router._ORDER_STORE.pop(order_id)  # read the database, as another instance would
    detail = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER)
    assert detail.status_code == 200
    from_rows = [
        {"sku": r.sku, "product_name": r.product_name, "unit_price": float(r.unit_price), "quantity": r.quantity}
        for r in _lines(db_session, order_id)
    ]
    assert detail.json()["items"] == from_rows == db_session.get(EcomOrderModel, order_id).items
    listed = {o["order_id"]: o for o in client.get("/ecommerce/orders", headers=OWNER).json()}
    assert listed[order_id]["items"] == detail.json()["items"]


def test_checkout_of_a_sku_outside_the_catalog_is_404_and_stores_nothing(client, db_session):
    """One unknown SKU refuses the whole cart: no order, no line, and the known product keeps its stock."""
    known = _product(client, 4.0, stock=10)
    outside = {"sku": f"SKU-NOCAT-{uuid.uuid4().hex[:8]}", "name": "Not in the catalog", "price": 3.0}
    resp = _checkout(client, [(known, 1), (outside, 1)])
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == f"Product {outside['sku']} not found."
    stored = select(EcomOrderLineModel.id).where(EcomOrderLineModel.sku.in_([known["sku"], outside["sku"]]))
    assert db_session.scalars(stored).all() == []
    stock = db_session.execute(
        text("SELECT stock_quantity FROM ecommerce_products WHERE sku = :sku"), {"sku": known["sku"]}
    ).scalar_one()
    assert stock == 10


def test_failed_checkout_writes_no_order_and_no_lines(client, db_session):
    plenty, scarce = _product(client, 4.0, stock=10), _product(client, 6.0, stock=1)
    before = db_session.execute(text("SELECT count(*) FROM ecommerce_order_lines")).scalar_one()
    resp = _checkout(client, [(plenty, 1), (scarce, 2)])
    assert resp.status_code == 409
    db_session.expire_all()
    assert db_session.execute(text("SELECT count(*) FROM ecommerce_order_lines")).scalar_one() == before


def test_deleting_an_order_deletes_its_lines(client, db_session):
    product = _product(client, 7.0)
    order_id = _checkout(client, [(product, 1)]).json()["order_id"]
    assert len(_lines(db_session, order_id)) == 1
    if db_session.bind.dialect.name == "postgresql":
        db_session.execute(text("DELETE FROM ecommerce_orders WHERE order_id = :oid"), {"oid": order_id})
        db_session.commit()
        assert _lines(db_session, order_id) == []
    else:
        # SQLite (offline runs) does not enforce foreign keys; check the DDL.
        ddl = db_session.execute(
            text("SELECT sql FROM sqlite_master WHERE name = 'ecommerce_order_lines'")
        ).scalar_one()
        assert "ON DELETE CASCADE" in ddl and "REFERENCES ecommerce_orders (order_id)" in ddl


def test_domain_reset_keeps_database_orders_and_lines_together(client, db_session):
    """The reset clears in-memory stores only; an order and its lines stay or go together."""
    product = _product(client, 9.0)
    order_id = _checkout(client, [(product, 2)]).json()["order_id"]
    ecommerce_router.reset_ecommerce_store()
    db_session.expire_all()
    assert db_session.get(EcomOrderModel, order_id) is not None
    assert len(_lines(db_session, order_id)) == 1
    orphans = db_session.execute(
        text(
            "SELECT count(*) FROM ecommerce_order_lines l "
            "WHERE NOT EXISTS (SELECT 1 FROM ecommerce_orders o WHERE o.order_id = l.order_id)"
        )
    ).scalar_one()
    assert orphans == 0


def test_a_line_that_cannot_be_stored_rolls_back_the_whole_order(client, db_session, monkeypatch):
    """Order and lines share one transaction: a failing line insert stores neither (503)."""
    product = _product(client, 8.0, stock=5)
    real = ecommerce_router.EcomOrderLineModel

    def broken_line(**kwargs):
        return real(**{**kwargs, "quantity": 0})  # violates ck_ecommerce_order_lines_quantity_positive

    monkeypatch.setattr(ecommerce_router, "EcomOrderLineModel", broken_line)
    orders_before = db_session.execute(text("SELECT count(*) FROM ecommerce_orders")).scalar_one()
    resp = _checkout(client, [(product, 1)])
    assert resp.status_code == 503
    db_session.expire_all()
    assert db_session.execute(text("SELECT count(*) FROM ecommerce_orders")).scalar_one() == orders_before
    stock = db_session.execute(
        text("SELECT stock_quantity FROM ecommerce_products WHERE sku = :sku"), {"sku": product["sku"]}
    ).scalar_one()
    assert stock == 5  # the stock decrement was rolled back too
