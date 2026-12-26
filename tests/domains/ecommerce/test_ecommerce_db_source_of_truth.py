"""PostgreSQL is the source of truth for the e-commerce catalog and orders (roadmap P1-3).

Serverless instances do not share memory. A product created, repriced or
discontinued on one instance is a database row the next instance has never
seen in its module stores. These tests make "another instance" by writing the
row straight to the database (or clearing the in-memory store) and check that
the catalog, the cart check, checkout and order reads all answer from it.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.main import app
from app.models.ecommerce import EcomOrderModel, EcomProductModel
from app.routers import ecommerce as ecommerce_router
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
ADMIN = auth_headers("admin@qahub.io")


def _db_only_product(db, *, price: str = "12.50", stock: int = 7, active: bool = True) -> str:
    """A catalog row that exists only in the database (created by another instance)."""
    sku = f"SKU-DBO-{uuid.uuid4().hex[:10].upper()}"
    db.add(
        EcomProductModel(
            sku=sku,
            name="Made on another instance",
            category="ELECTRONICS",
            price=Decimal(price),
            stock_quantity=stock,
            weight_kg=Decimal("1.25"),
            is_active=active,
        )
    )
    db.commit()
    assert sku not in ecommerce_router._PRODUCT_STORE
    return sku


def _stock(db, sku: str) -> int:
    db.expire_all()
    return db.get(EcomProductModel, sku).stock_quantity


def _checkout(client, sku: str, *, price: float, quantity: int = 1):
    return client.post(
        "/ecommerce/checkout",
        headers=OWNER,
        json={
            "customer_id": "CUST-DB-TRUTH",
            "customer_email": "passenger@qahub.io",
            "items": [{"sku": sku, "product_name": "x", "unit_price": price, "quantity": quantity}],
        },
    )


def _catalog(client) -> dict:
    return {p["sku"]: p for p in client.get("/ecommerce/products", params={"limit": 200}).json()}


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


def test_catalog_lists_a_product_that_is_only_in_the_database(client, db_session):
    sku = _db_only_product(db_session)
    listed = _catalog(client)
    assert listed[sku] == {
        "sku": sku,
        "name": "Made on another instance",
        "category": "ELECTRONICS",
        "price": 12.5,
        "stock_quantity": 7,
        "weight_kg": 1.25,
        "is_active": True,
    }


def test_catalog_shows_a_price_change_made_on_another_instance(client, db_session):
    sku = f"SKU-RPR-{uuid.uuid4().hex[:10].upper()}"
    product = {
        "sku": sku,
        "name": "Repriced",
        "category": "BOOKS",
        "price": 10.0,
        "stock_quantity": 3,
        "is_active": True,
    }
    assert client.post("/ecommerce/products", json=product, headers=ADMIN).status_code == 201
    row = db_session.get(EcomProductModel, sku)
    row.price, row.name, row.is_active = Decimal("14.00"), "Repriced elsewhere", False
    db_session.commit()

    listed = _catalog(client)[sku]
    assert (listed["price"], listed["name"], listed["is_active"]) == (14.0, "Repriced elsewhere", False)


def test_created_product_stores_its_weight_and_category_updates(client, db_session):
    sku = f"SKU-WGT-{uuid.uuid4().hex[:10].upper()}"
    product = {"sku": sku, "name": "Heavy", "category": "BOOKS", "price": 10.0, "stock_quantity": 3, "weight_kg": 2.5}
    assert client.post("/ecommerce/products", json=product, headers=ADMIN).status_code == 201
    assert (
        client.post("/ecommerce/products", json={**product, "category": "HOME_GOODS"}, headers=ADMIN).status_code == 201
    )
    db_session.expire_all()
    row = db_session.get(EcomProductModel, sku)
    assert (row.weight_kg, row.category) == (Decimal("2.50"), "HOME_GOODS")


# ---------------------------------------------------------------------------
# Cart check (also typed, roadmap P1-2)
# ---------------------------------------------------------------------------


def test_cart_validate_finds_a_product_that_is_only_in_the_database(client, db_session):
    sku = _db_only_product(db_session)
    resp = client.post("/ecommerce/cart/validate", json={"items": [{"sku": sku, "unit_price": 12.5, "quantity": 2}]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["items_count"] == 1


def test_cart_validate_rejects_a_product_discontinued_on_another_instance(client, db_session):
    sku = _db_only_product(db_session, active=False)
    resp = client.post("/ecommerce/cart/validate", json={"items": [{"sku": sku, "unit_price": 12.5, "quantity": 1}]})
    assert resp.status_code == 400
    assert resp.json()["detail"] == f"Product {sku} is discontinued."


def test_cart_validate_refuses_a_price_that_is_not_the_catalogs(client, db_session):
    sku = _db_only_product(db_session)
    body = {"items": [{"sku": sku, "unit_price": 0.01, "quantity": 2}]}
    resp = client.post("/ecommerce/cart/validate", json=body)
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == f"Price mismatch for {sku}: client asserted 0.01, authoritative is 12.5"

    # The simulated stale cart still takes the line as sent.
    stale = client.post("/ecommerce/cart/validate", json=body, headers={"X-Simulate-Defect": "DEF-EC-005"})
    assert (stale.status_code, stale.json()["totals"]["subtotal"]) == (200, 0.02)


def test_cart_validate_applies_seed_promos_even_when_the_store_was_emptied(client):
    sku = next(iter(ecommerce_router._PRODUCT_STORE))
    price = ecommerce_router._PRODUCT_STORE[sku].price
    ecommerce_router._PROMO_STORE.clear()
    try:
        resp = client.post(
            "/ecommerce/cart/validate",
            json={"items": [{"sku": sku, "unit_price": price, "quantity": 5}], "promo_code": "SUMMER20"},
        )
    finally:
        ecommerce_router.reset_ecommerce_store()
    assert resp.status_code == 200, resp.text
    assert resp.json()["applied_promo"] == "SUMMER20"


def test_cart_validate_body_is_a_typed_model_in_openapi():
    body = app.openapi()["paths"]["/ecommerce/cart/validate"]["post"]["requestBody"]["content"]["application/json"][
        "schema"
    ]
    assert body == {"$ref": "#/components/schemas/CartValidateRequest"}
    schema = app.openapi()["components"]["schemas"]["CartValidateRequest"]
    assert set(schema["properties"]) == {"items", "shipping_tier", "promo_code"}
    assert "required" not in schema  # an empty or missing item list still answers 400, as before


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="no-items-key"),
        pytest.param({"items": []}, id="empty-items"),
    ],
)
def test_cart_validate_empty_cart_is_still_400(client, body):
    resp = client.post("/ecommerce/cart/validate", json=body)
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Cart cannot be empty."


def test_cart_validate_keeps_the_lenient_fields(client):
    """name stands in for product_name and an unknown shipping tier falls back to STANDARD, as before."""
    sku = next(iter(ecommerce_router._PRODUCT_STORE))
    price = ecommerce_router._PRODUCT_STORE[sku].price
    item = {"sku": sku, "name": "Alias", "unit_price": price, "quantity": 1, "extra_key": "ignored"}
    lenient = client.post("/ecommerce/cart/validate", json={"items": [item], "shipping_tier": "TELEPORT"})
    standard = client.post("/ecommerce/cart/validate", json={"items": [item], "shipping_tier": "STANDARD"})
    assert lenient.status_code == standard.status_code == 200, lenient.text
    assert lenient.json() == standard.json()


@pytest.mark.parametrize(
    "item",
    [
        pytest.param({"sku": "SKU-X", "unit_price": 0, "quantity": 1}, id="zero-price"),
        pytest.param({"sku": "SKU-X", "unit_price": 1.0, "quantity": 100}, id="quantity-over-99"),
        pytest.param({"unit_price": 1.0, "quantity": 1}, id="no-sku"),
        pytest.param("not-an-object", id="not-an-object"),
        pytest.param({"sku": "S" * 65, "unit_price": 1.0, "quantity": 1}, id="sku-too-long"),
    ],
)
def test_cart_validate_bad_item_is_422_not_500(client, item):
    resp = client.post("/ecommerce/cart/validate", json={"items": [item]})
    assert resp.status_code == 422, resp.text


def test_cart_validate_caps_the_item_count(client):
    sku = next(iter(ecommerce_router._PRODUCT_STORE))
    price = ecommerce_router._PRODUCT_STORE[sku].price
    items = [{"sku": sku, "unit_price": price, "quantity": 1}] * 201
    assert client.post("/ecommerce/cart/validate", json={"items": items}).status_code == 422


# ---------------------------------------------------------------------------
# Checkout
# ---------------------------------------------------------------------------


def test_checkout_decrements_stock_of_a_product_that_is_only_in_the_database(client, db_session):
    sku = _db_only_product(db_session, stock=3)
    resp = _checkout(client, sku, price=12.5, quantity=2)
    assert resp.status_code == 201, resp.text
    assert _stock(db_session, sku) == 1
    assert _catalog(client)[sku]["stock_quantity"] == 1

    short = _checkout(client, sku, price=12.5, quantity=2)
    assert short.status_code == 409
    assert short.json()["detail"] == f"Insufficient inventory for {sku}: requested 2, available 1"
    assert _stock(db_session, sku) == 1


def test_checkout_checks_the_price_stored_by_another_instance(client, db_session):
    sku = _db_only_product(db_session, price="30.00")
    resp = _checkout(client, sku, price=12.5)
    assert resp.status_code == 400
    assert resp.json()["detail"] == f"Price mismatch for {sku}: client asserted 12.5, authoritative is 30.0"


@pytest.mark.parametrize("sent", [0.01, 29.99, 30.01, 31.0])
def test_checkout_refuses_any_price_but_the_catalogs(client, db_session, sent):
    """Also one cent off: the prices are compared in whole cents."""
    sku = _db_only_product(db_session, price="30.00")
    resp = _checkout(client, sku, price=sent)
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == f"Price mismatch for {sku}: client asserted {sent}, authoritative is 30.0"
    assert _stock(db_session, sku) == 7


def test_checkout_charges_and_stores_the_catalog_price(client, db_session):
    """A price that only differs below a cent is accepted, but it is not what the order uses."""
    sku = _db_only_product(db_session, price="30.00", stock=99)
    resp = _checkout(client, sku, price=30.004, quantity=99)
    assert resp.status_code == 201, resp.text
    order = db_session.get(EcomOrderModel, resp.json()["order_id"])
    assert order.subtotal == Decimal("2970.00")
    assert [line["unit_price"] for line in order.items] == [30.0]
    assert [line.unit_price for line in order.lines] == [Decimal("30.0")]


def test_checkout_refuses_a_product_discontinued_on_another_instance(client, db_session):
    sku = _db_only_product(db_session, active=False)
    resp = _checkout(client, sku, price=12.5)
    assert resp.status_code == 400
    assert resp.json()["detail"] == f"Product {sku} is discontinued."
    assert _stock(db_session, sku) == 7


def test_checkout_refuses_a_sku_no_instance_knows(client):
    resp = _checkout(client, "SKU-NOBODY-HAS-IT", price=0.01)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Product SKU-NOBODY-HAS-IT not found."


def test_the_price_defect_skips_the_price_check_only(client, db_session):
    """DEF-EC-003 trusts the client's price; it does not make an unknown or discontinued product sellable."""

    def tampered(sku: str):
        return client.post(
            "/ecommerce/checkout",
            headers={**OWNER, "X-Simulate-Defect": "DEF-EC-003"},
            json={
                "customer_id": "CUST-DB-TRUTH",
                "customer_email": "passenger@qahub.io",
                "items": [{"sku": sku, "unit_price": 0.5, "quantity": 1}],
                "client_asserted_total": 0.5,
            },
        )

    sold = tampered(_db_only_product(db_session))
    assert (sold.status_code, sold.json()["total_amount"]) == (201, 0.5)
    assert db_session.get(EcomOrderModel, sold.json()["order_id"]).items[0]["unit_price"] == 0.5
    assert tampered(_db_only_product(db_session, active=False)).status_code == 400
    assert tampered("SKU-NOBODY-HAS-IT").status_code == 404


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------


def test_cached_order_shows_a_status_change_made_on_another_instance(client, db_session):
    sku = _db_only_product(db_session)
    order_id = _checkout(client, sku, price=12.5).json()["order_id"]
    assert order_id in ecommerce_router._ORDER_STORE  # this instance cached it at checkout

    row = db_session.get(EcomOrderModel, order_id)
    row.status, row.tracking_number = "SHIPPED", "TRK-ELSEWHERE"
    db_session.commit()

    detail = client.get(f"/ecommerce/orders/{order_id}", headers=OWNER)
    assert detail.status_code == 200
    body = detail.json()
    assert (body["status"], body["tracking_number"]) == ("SHIPPED", "TRK-ELSEWHERE")
    assert list(body)[:3] == ["order_id", "customer_id", "customer_email"]


# ---------------------------------------------------------------------------
# GET /ecommerce/defects (roadmap P2-11)
# ---------------------------------------------------------------------------


def test_defects_route_declares_its_response_model():
    schema = app.openapi()["paths"]["/ecommerce/defects"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]
    assert schema["type"] == "array"
    assert schema["items"] == {"$ref": "#/components/schemas/EcommerceDefectSummary"}


def test_defects_body_is_unchanged_by_the_response_model(client):
    resp = client.get("/ecommerce/defects")
    assert resp.status_code == 200
    legacy = JSONResponse(
        jsonable_encoder(ecommerce_router.defect_catalog(ecommerce_router.ECOMMERCE_DEFECT_REGISTRY))
    ).body
    assert resp.content == legacy
    assert [d["id"] for d in resp.json()] == [f"DEF-EC-00{n}" for n in range(1, 7)]
