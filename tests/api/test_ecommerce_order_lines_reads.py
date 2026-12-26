"""Order reads come from ``ecommerce_order_lines`` (gap review S4, part 2).

GET /ecommerce/orders, GET /ecommerce/orders/{id} (database path) and the
refund's default SKU read an order's lines from ``ecommerce_order_lines`` by
``line_no`` when the order has rows there, and from the JSON column
``ecommerce_orders.items`` when it has none (orders placed before the table and
not backfilled yet). The response is byte-for-byte what the JSON gave.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Iterator

from sqlalchemy import delete, event, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from app.core.auth import User
from app.models.ecommerce import EcomOrderLineModel, EcomOrderModel, EcomReturnModel
from app.routers import ecommerce as ecommerce_router
from tests.conftest import auth_headers, auth_headers_for_user

OWNER = auth_headers("passenger@qahub.io")
ADMIN = auth_headers("admin@qahub.io")


def _product(client, price: float) -> dict[str, Any]:
    product = {
        "sku": f"SKU-RD-{uuid.uuid4().hex[:10].upper()}",
        "name": f"Line Read Widget {price}",
        "category": "ELECTRONICS",
        "price": price,
        "stock_quantity": 100,
        "weight_kg": 0.5,
        "is_active": True,
    }
    assert client.post("/ecommerce/products", json=product, headers=ADMIN).status_code == 201
    return product


def _checkout(client, lines: list[dict[str, Any]], headers=OWNER) -> str:
    resp = client.post(
        "/ecommerce/checkout",
        headers=headers,
        json={"customer_id": "CUST-READS", "customer_email": "passenger@qahub.io", "items": lines},
    )
    assert resp.status_code == 201, resp.text
    order_id = resp.json()["order_id"]
    # Answer from the database, not from this instance's in-memory copy of the order.
    ecommerce_router._ORDER_STORE.pop(order_id, None)
    return order_id


def _line(product: dict[str, Any], quantity: int) -> dict[str, Any]:
    return {
        "sku": product["sku"],
        "product_name": product["name"],
        "unit_price": product["price"],
        "quantity": quantity,
    }


def _listed(client, order_id: str, headers=OWNER) -> dict[str, Any]:
    resp = client.get("/ecommerce/orders", params={"limit": 200}, headers=headers)
    assert resp.status_code == 200, resp.text
    return {o["order_id"]: o for o in resp.json()}[order_id]


def _drop_rows(db, order_id: str) -> None:
    db.execute(delete(EcomOrderLineModel).where(EcomOrderLineModel.order_id == order_id))
    db.commit()


def _order_json(db, order_id: str) -> list[dict[str, Any]]:
    db.expire_all()
    return db.get(EcomOrderModel, order_id).items


def test_table_rows_win_over_the_json(client, db_session):
    first, second = _product(client, 19.99), _product(client, 5.0)
    order_id = _checkout(client, [_line(first, 2), _line(second, 1)])
    db_session.execute(
        update(EcomOrderLineModel)
        .where(EcomOrderLineModel.order_id == order_id, EcomOrderLineModel.line_no == 2)
        .values(product_name="Renamed in the table", quantity=4)
    )
    db_session.commit()

    expected = [_line(first, 2), {**_line(second, 4), "product_name": "Renamed in the table"}]
    detail = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER)
    assert detail.status_code == 200
    assert detail.json()["items"] == expected
    assert _listed(client, order_id)["items"] == expected
    assert _order_json(db_session, order_id) == [_line(first, 2), _line(second, 1)]  # JSON untouched


def test_lines_come_in_line_no_order(client, db_session):
    first, second = _product(client, 3.0), _product(client, 4.0)
    order_id = _checkout(client, [_line(first, 1), _line(second, 1)])
    # Renumber: second line becomes 1, first becomes 2 (via 3 to keep (order_id, line_no) unique).
    q = update(EcomOrderLineModel).where(EcomOrderLineModel.order_id == order_id)
    db_session.execute(q.where(EcomOrderLineModel.sku == first["sku"]).values(line_no=3))
    db_session.execute(q.where(EcomOrderLineModel.sku == second["sku"]).values(line_no=1))
    db_session.execute(q.where(EcomOrderLineModel.sku == first["sku"]).values(line_no=2))
    db_session.commit()

    skus = [line["sku"] for line in client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).json()["items"]]
    assert skus == [second["sku"], first["sku"]]
    assert [line["sku"] for line in _listed(client, order_id)["items"]] == [second["sku"], first["sku"]]


def test_json_fallback_when_the_order_has_no_rows(client, db_session):
    product = _product(client, 7.25)
    order_id = _checkout(client, [_line(product, 3)])
    expected = [{**_line(product, 3), "product_name": "Only in the JSON"}]
    db_session.execute(update(EcomOrderModel).where(EcomOrderModel.order_id == order_id).values(items=expected))
    db_session.commit()
    _drop_rows(db_session, order_id)

    assert client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).json()["items"] == expected
    assert _listed(client, order_id)["items"] == expected


def test_response_bytes_match_the_json_read_for_a_checkout_order(client, db_session):
    """Rows and JSON give the same bytes: same keys, same order, floats stay floats."""
    catalog, whole, older = _product(client, 19.99), _product(client, 20), _product(client, 5.0)
    on_postgres = db_session.bind.dialect.name == "postgresql"
    # Checkout stores the catalog price (cents), but orders placed before it checked every
    # line may hold any price: give the last line one, in both places. A 17-digit float
    # only round-trips on PostgreSQL: SQLite (offline runs) returns NUMERIC
    # with 10 decimal places.
    long_price = 0.1 + 0.2 if on_postgres else 0.15
    lines = [_line(catalog, 2), _line(whole, 1), _line(older, 99)]
    order_id = _checkout(client, lines)
    lines = [*_order_json(db_session, order_id)[:2], {**lines[2], "unit_price": long_price}]
    db_session.execute(update(EcomOrderModel).where(EcomOrderModel.order_id == order_id).values(items=lines))
    db_session.execute(
        update(EcomOrderLineModel)
        .where(EcomOrderLineModel.order_id == order_id, EcomOrderLineModel.line_no == 3)
        .values(unit_price=Decimal(str(long_price)))
    )
    db_session.commit()

    detail_from_rows = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).content
    item_from_rows = _listed(client, order_id)
    assert b'"unit_price":20.0,' in detail_from_rows
    assert f'"unit_price":{long_price!r},'.encode() in detail_from_rows

    _drop_rows(db_session, order_id)  # the pre-change read: JSON only
    assert client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).content == detail_from_rows
    assert _listed(client, order_id) == item_from_rows
    assert item_from_rows["items"] == _order_json(db_session, order_id)


def test_list_orders_loads_lines_in_one_query_not_one_per_order(client, db_session):
    shopper = User(
        id=200_000 + uuid.uuid4().int % 700_000,
        email="lines.shopper@example.test",
        name="Lines Shopper",
        role="passenger",
    )
    headers = auth_headers_for_user(shopper)
    product = _product(client, 2.5)

    def statements_for_list() -> tuple[int, int]:
        with _count_statements() as seen:
            resp = client.get("/ecommerce/orders", headers=headers)
        assert resp.status_code == 200
        assert all(o["items"] for o in resp.json())
        return len(resp.json()), len(seen)

    for _ in range(2):
        _checkout(client, [_line(product, 1), _line(product, 2)], headers=headers)
    two_orders, queries_for_two = statements_for_list()
    for _ in range(4):
        _checkout(client, [_line(product, 1)], headers=headers)
    six_orders, queries_for_six = statements_for_list()

    assert (two_orders, six_orders) == (2, 6)
    assert queries_for_six == queries_for_two
    assert queries_for_two <= 3  # orders page + its lines (+ at most one auth lookup)


def test_refund_default_sku_is_the_first_table_line(client, db_session):
    first, second = _product(client, 11.0), _product(client, 12.0)
    order_id = _checkout(client, [_line(first, 1), _line(second, 1)])
    # The table's line 1 now names the second product; the JSON still lists the first one first.
    db_session.execute(
        update(EcomOrderLineModel)
        .where(EcomOrderLineModel.order_id == order_id, EcomOrderLineModel.line_no == 1)
        .values(sku=second["sku"])
    )
    db_session.commit()

    return_id = f"RET-RD-{uuid.uuid4().hex[:10]}"
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": return_id, "order_id": order_id, "amount": 12.0, "reason": "Changed my mind"},
    )
    assert resp.status_code == 201, resp.text
    db_session.expire_all()
    assert db_session.scalar(select(EcomReturnModel.sku).where(EcomReturnModel.return_id == return_id)) == second["sku"]


def test_refund_default_sku_falls_back_to_the_json(client, db_session):
    product = _product(client, 13.0)
    order_id = _checkout(client, [_line(product, 1)])
    _drop_rows(db_session, order_id)

    return_id = f"RET-RD-{uuid.uuid4().hex[:10]}"
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": return_id, "order_id": order_id, "amount": 13.0, "reason": "Damaged"},
    )
    assert resp.status_code == 201, resp.text
    db_session.expire_all()
    assert (
        db_session.scalar(select(EcomReturnModel.sku).where(EcomReturnModel.return_id == return_id)) == product["sku"]
    )


def test_a_failing_line_read_is_503(client, monkeypatch):
    product = _product(client, 6.0)
    order_id = _checkout(client, [_line(product, 1)])

    def broken(_order):
        raise OperationalError("SELECT ecommerce_order_lines", {}, Exception("connection lost"))

    monkeypatch.setattr(ecommerce_router, "_order_lines", broken)
    assert client.get(f"/ecommerce/orders/{order_id}", headers=OWNER).status_code == 503
    resp = client.post(
        "/ecommerce/refunds",
        headers=OWNER,
        json={"return_id": f"RET-RD-{uuid.uuid4().hex[:10]}", "order_id": order_id, "amount": 6.0, "reason": "x"},
    )
    assert resp.status_code == 503


@contextmanager
def _count_statements() -> Iterator[list[str]]:
    seen: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            seen.append(statement)

    event.listen(Engine, "before_cursor_execute", before)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", before)
