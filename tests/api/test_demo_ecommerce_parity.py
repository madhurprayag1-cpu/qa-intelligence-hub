"""The browser-only E-commerce demo (frontend/src/demo/ecommerceDemo.ts) must give the same answers as the real API.

The demo takes prices, promo, shipping and tax from the server's cart check; this test shows that checkout's total is
that same number, and that the order list and the stock move the way the demo keeps them.
Both sides run the scenarios in frontend/src/demo/ecommerceScenarios.json; this test compares the real API with the
stored expectations, and ecommerceDemo.test.ts compares the demo with the same expectations (its fake server answers
the cart check with the stored `validate_totals`).
Regenerate them with UPDATE_DEMO_EXPECT=1 after a deliberate rule change, and update ecommerceDemo.ts to match.
"""

import json
import os
from pathlib import Path

import pytest
from tests.conftest import authenticated

PATH = Path(__file__).resolve().parents[2] / "frontend/src/demo/ecommerceScenarios.json"
DATA = json.loads(PATH.read_text())
NAMES = {c["sku"]: c["name"] for c in DATA["catalog"]}


def stock(client) -> dict[str, int]:
    return {p["sku"]: p["stock_quantity"] for p in client.get("/ecommerce/products").json()}


def observe(client, scenario) -> list[dict]:
    out: list[dict] = []
    placed: list[str] = []

    def do(step):
        op = step["op"]
        if op == "checkout":
            items = [
                {
                    "sku": line["sku"],
                    "product_name": NAMES.get(line["sku"], "Unknown"),
                    "unit_price": line["price"],
                    "quantity": line["quantity"],
                }
                for line in step["lines"]
            ]
            promo = step["promo"]
            check = {"items": items, "shipping_tier": step["tier"], **({"promo_code": promo} if promo else {})}
            validated = client.post("/ecommerce/cart/validate", json=check)
            before = stock(client)
            r = client.post(
                "/ecommerce/checkout",
                json={
                    "cart_id": "CART-DEMO",
                    "payment_method": "CREDIT_CARD",
                    "customer_id": "CUST-DEMO",
                    "customer_email": "demo@example.org",
                    "items": items,
                    "shipping_tier": step["tier"],
                    "shipping_address": DATA["address"],
                    **({"promo_code": promo} if promo else {}),
                },
            )
            after = stock(client)
            moved = {k: before[k] - after[k] for k in sorted(before) if before[k] != after[k]}
            if r.status_code != 201:
                return {"op": op, "code": r.status_code, "stock_moved": moved}
            body = r.json()
            placed.append(body["order_id"])
            return {
                "op": op,
                "code": 201,
                "status": body["status"],
                "total_amount": body["total_amount"],
                "validate_totals": validated.json()["totals"],
                "stock_moved": moved,
            }
        if op == "orders":
            rows = client.get("/ecommerce/orders").json()
            mine = [o for o in rows if o["order_id"] in placed]
            return {
                "op": op,
                "newest_first": [placed.index(o["order_id"]) for o in mine],
                "totals": [o["total_amount"] for o in mine],
                "statuses": sorted({o["status"] for o in mine}),
                "lines": [[[i["sku"], i["quantity"]] for i in o["items"]] for o in mine],
            }
        raise AssertionError(op)

    with authenticated(client):
        for step in scenario["steps"]:
            out.append(do(step))
    return out


@pytest.mark.requirement("REQ-EC-CHECKOUT-001")
@pytest.mark.parametrize("index", range(len(DATA["scenarios"])))
def test_demo_ecommerce_scenarios_match_the_real_api(client, index):
    scenario = DATA["scenarios"][index]
    observed = observe(client, scenario)
    for row in observed:
        if row["op"] == "checkout" and row["code"] == 201:
            assert row["total_amount"] == row["validate_totals"]["total_amount"], scenario["name"]
    if os.environ.get("UPDATE_DEMO_EXPECT") == "1":
        scenario["expect"] = observed
        PATH.write_text(json.dumps(DATA, indent=1) + "\n")
    assert observed == scenario["expect"], scenario["name"]
