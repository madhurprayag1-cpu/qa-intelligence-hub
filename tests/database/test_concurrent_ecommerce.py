"""E-commerce stock, refund and order status rules under real concurrency on PostgreSQL.

The router serialises its writes with a thread lock, which only covers one
process. Each "instance" below is a second copy of the router module with its
own lock and its own in-memory stores, sharing nothing but the database, as two
server processes do. What the tests assert must therefore come from the
database: row locks, the guarded stock UPDATE and the unique keys.

No sleeps: a test first holds the contested row in its own transaction, waits
until PostgreSQL itself reports every request as blocked behind it, and then
lets go. All requests are inside the handler at the same time on every run.

The full suite runs on PostgreSQL (AGENTS.md); SQLite has no row locks, so
there these tests fail with a clear message.
"""

from __future__ import annotations

import importlib.util
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any, Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from app.core.errors import register_error_handlers
from app.db.database import engine
from app.models.ecommerce import EcomOrderModel, EcomProductModel, EcomReturnModel
from app.routers import ecommerce as ecommerce_router
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
WORKERS = 8
WAIT_SECONDS = 20


@pytest.fixture(scope="module")
def instances() -> Iterator[list[TestClient]]:
    """Eight server instances: one router copy each, with its own lock and memory."""
    clients, names = [], []
    for number in range(WORKERS):
        name = f"app.routers._ecommerce_instance_{number}"
        spec = importlib.util.spec_from_file_location(name, ecommerce_router.__file__)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # pydantic resolves the body models through sys.modules
        names.append(name)
        spec.loader.exec_module(module)
        assert module._STORE_LOCK is not ecommerce_router._STORE_LOCK
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(module.router)
        clients.append(TestClient(app, headers=OWNER))
    yield clients
    for name in names:
        del sys.modules[name]


@pytest.fixture()
def side_engine() -> Iterator[Engine]:
    """The test's own connections, outside the app's pool of ten."""
    assert engine.dialect.name == "postgresql", "these tests need PostgreSQL row locks: set DATABASE_URL (AGENTS.md)"
    own = create_engine(engine.url, poolclass=NullPool)
    yield own
    own.dispose()


def _blocked_behind(observer: Connection, holder_pid: int) -> int:
    """How many sessions wait for the holder's locks, directly or behind another waiter."""
    rows = observer.execute(
        text("SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity WHERE datname = current_database()")
    ).all()
    observer.rollback()
    chain = {holder_pid}
    while True:
        behind = {pid for pid, blockers in rows if chain & set(blockers)} - chain
        if not behind:
            return len(chain) - 1
        chain |= behind


def _wait_until_blocked(side: Engine, holder: Connection, count: int) -> None:
    holder_pid = holder.execute(text("SELECT pg_backend_pid()")).scalar_one()
    deadline = time.monotonic() + WAIT_SECONDS
    with side.connect() as observer:
        while (seen := _blocked_behind(observer, holder_pid)) < count:
            assert time.monotonic() < deadline, f"{seen} of {count} requests reached the locked row"


def _together(side: Engine, lock_statement: Any, calls: list[Callable[[], Any]]) -> list[Any]:
    """Run ``calls`` in parallel, all of them blocked on the row(s) locked here before any may go on."""
    with side.connect() as holder, ThreadPoolExecutor(max_workers=len(calls)) as pool:
        holder.execute(lock_statement)
        futures = [pool.submit(call) for call in calls]
        try:
            _wait_until_blocked(side, holder, len(calls))
        finally:
            holder.rollback()
        return [future.result(timeout=WAIT_SECONDS) for future in futures]


def _product(side: Engine, *, stock: int, price: str = "10.00", tag: str = "") -> str:
    sku = f"SKU-CC-{tag}{uuid.uuid4().hex[:10].upper()}"
    with side.begin() as conn:
        conn.execute(
            EcomProductModel.__table__.insert().values(
                sku=sku,
                name="Concurrency Widget",
                category="ELECTRONICS",
                price=Decimal(price),
                stock_quantity=stock,
                weight_kg=Decimal("0.50"),
                is_active=True,
            )
        )
    return sku


def _cart(*skus: str, quantity: int = 1) -> dict[str, Any]:
    return {
        "customer_id": "CUST-CONCURRENT",
        "customer_email": "concurrency@example.test",
        "items": [{"sku": sku, "unit_price": 10.0, "quantity": quantity} for sku in skus],
    }


def _order(client: TestClient, side: Engine, status: str = "PAYMENT_AUTHORIZED") -> str:
    """An order of 2 x 10.00: total 26.59 with shipping (4.99) and tax (1.60)."""
    resp = client.post("/ecommerce/checkout", json=_cart(_product(side, stock=5), quantity=2))
    assert resp.status_code == 201, resp.text
    assert resp.json()["total_amount"] == 26.59
    order_id = resp.json()["order_id"]
    with side.begin() as conn:
        conn.execute(update(EcomOrderModel).where(EcomOrderModel.order_id == order_id).values(status=status))
    return order_id


def _stock(side: Engine, sku: str) -> int:
    with side.connect() as conn:
        return conn.execute(select(EcomProductModel.stock_quantity).where(EcomProductModel.sku == sku)).scalar_one()


def _lock_order(order_id: str):
    return select(EcomOrderModel.order_id).where(EcomOrderModel.order_id == order_id).with_for_update()


def _refund(client: TestClient, order_id: str, return_id: str, amount: float):
    body = {"return_id": return_id, "order_id": order_id, "amount": amount}
    return client.post("/ecommerce/refunds", json=body)


def _return_id() -> str:
    return f"RMA-CC-{uuid.uuid4().hex[:12]}"


def test_eight_buyers_of_the_last_item_get_one_order(side_engine, instances):
    sku = _product(side_engine, stock=1)
    lock = select(EcomProductModel.sku).where(EcomProductModel.sku == sku).with_for_update()
    calls = [lambda c=c: c.post("/ecommerce/checkout", json=_cart(sku)) for c in instances]

    responses = _together(side_engine, lock, calls)

    assert sorted(r.status_code for r in responses) == [201] + [409] * (WORKERS - 1)
    refused = {r.json()["detail"] for r in responses if r.status_code == 409}
    assert refused == {f"Insufficient inventory for {sku}: requested 1, available 0"}
    assert _stock(side_engine, sku) == 0


def test_shipping_and_cancelling_one_order_at_once_lets_only_one_through(side_engine, instances):
    order_id = _order(instances[0], side_engine, status="PROCESSING")
    path = f"/ecommerce/orders/{order_id}/status"
    calls = [
        lambda: instances[0].put(path, json={"status": "SHIPPED"}),
        lambda: instances[1].put(path, json={"status": "CANCELLED"}),
    ]

    shipped, cancelled = _together(side_engine, _lock_order(order_id), calls)

    assert sorted([shipped.status_code, cancelled.status_code]) == [200, 422]
    winner = "SHIPPED" if shipped.status_code == 200 else "CANCELLED"
    with side_engine.connect() as conn:
        row = conn.execute(
            select(EcomOrderModel.status, EcomOrderModel.tracking_number).where(EcomOrderModel.order_id == order_id)
        ).one()
    assert row.status == winner
    assert (row.tracking_number is not None) == (winner == "SHIPPED")


def test_two_refunds_at_once_cannot_pass_the_order_total_together(side_engine, instances):
    """20.00 fits the 26.59 order once, not twice."""
    order_id = _order(instances[0], side_engine)
    calls = [lambda c=c: _refund(c, order_id, _return_id(), 20.0) for c in instances[:2]]

    responses = _together(side_engine, _lock_order(order_id), calls)

    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    with side_engine.connect() as conn:
        paid = conn.execute(
            select(func.sum(EcomReturnModel.refund_amount)).where(EcomReturnModel.order_id == order_id)
        ).scalar_one()
    assert paid == Decimal("20.00")


def test_the_same_return_sent_to_two_instances_is_paid_once(side_engine, instances):
    order_id, return_id = _order(instances[0], side_engine), _return_id()
    calls = [lambda c=c: _refund(c, order_id, return_id, 5.0) for c in instances[:2]]

    responses = _together(side_engine, _lock_order(order_id), calls)

    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]


def test_a_return_id_another_instance_is_just_storing_is_409(side_engine, instances):
    """Two orders, so no shared order lock: the primary key decides, and the loser is told 409."""
    first, second = _order(instances[0], side_engine), _order(instances[0], side_engine)
    return_id = _return_id()
    with side_engine.connect() as other, ThreadPoolExecutor(max_workers=1) as pool:
        sku = other.execute(text("SELECT sku FROM ecommerce_order_lines WHERE order_id = :o"), {"o": first}).scalar()
        other.execute(
            EcomReturnModel.__table__.insert().values(
                return_id=return_id,
                order_id=first,
                sku=sku,
                quantity=1,
                reason="Stored by another instance",
                refund_amount=Decimal("5.00"),
                status="DISBURSED",
            )
        )
        future = pool.submit(_refund, instances[0], second, return_id, 5.0)
        try:
            _wait_until_blocked(side_engine, other, 1)
        finally:
            other.commit()
        resp = future.result(timeout=WAIT_SECONDS)

    assert resp.status_code == 409, resp.text
    with side_engine.connect() as conn:
        stored = conn.execute(
            select(EcomReturnModel.order_id).where(EcomReturnModel.return_id == return_id)
        ).scalar_one()
    assert stored == first


def test_carts_with_the_same_products_in_another_order_do_not_deadlock(side_engine, instances):
    """Another checkout holds A and goes on to B; a cart listing B first must not hold B while it waits for A."""
    sku_a, sku_b = _product(side_engine, stock=5, tag="A"), _product(side_engine, stock=5, tag="B")
    take = "UPDATE ecommerce_products SET stock_quantity = stock_quantity - 1 WHERE sku = :sku"
    with side_engine.connect() as other, ThreadPoolExecutor(max_workers=1) as pool:
        other.execute(text(take), {"sku": sku_a})
        future = pool.submit(instances[0].post, "/ecommerce/checkout", json=_cart(sku_b, sku_a))
        try:
            _wait_until_blocked(side_engine, other, 1)
            free = text(
                "SELECT count(*) FROM (SELECT 1 FROM ecommerce_products WHERE sku = :sku FOR UPDATE SKIP LOCKED) p"
            )
            b_is_free = other.execute(free, {"sku": sku_b}).scalar_one() == 1
            if b_is_free:
                other.execute(text(take), {"sku": sku_b})
                other.commit()
        finally:
            other.rollback()
        resp = future.result(timeout=WAIT_SECONDS)

    assert b_is_free, "the waiting checkout already holds B: the two would block each other"
    assert resp.status_code == 201, resp.text
    assert (_stock(side_engine, sku_a), _stock(side_engine, sku_b)) == (3, 3)
