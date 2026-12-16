"""Stored phone numbers keep only their last four digits (gap review: mask stored phones).

Two write paths kept a full phone number before this change:

* healthcare: the FHIR Patient copy masked ``telecom`` entries of system
  ``phone`` but kept ``sms``, ``fax`` and ``pager`` numbers in full;
* ecommerce: checkout saved ``shipping_address`` (free-form JSON) as sent, so a
  ``phone`` key landed in ``ecommerce_orders`` unmasked. Nothing reads it back.

Telecom MSISDNs and call destinations stay in full on purpose (identifiers and
itemised call records); see scripts/db/mask_stored_phones.py.
"""

import secrets

import pytest

from app.core.auth import User
from app.core.phone_masking import (
    is_masked_phone,
    is_phone_key,
    mask_phone_fields,
    needs_masking,
    unmasked_phone_keys,
)
from app.models.ecommerce import EcomOrderModel
from app.routers.ecommerce import reset_ecommerce_store
from app.routers.healthcare import _PATIENT_STORE, reset_healthcare_store
from tests.conftest import auth_headers_for_user

OWNER = User(id=98301, email="phone-owner@example.test", name="Phone Owner", role="passenger")


@pytest.fixture(autouse=True)
def clean_stores():
    reset_healthcare_store()
    reset_ecommerce_store()
    yield
    reset_healthcare_store()
    reset_ecommerce_store()


# --- helper ---------------------------------------------------------------------------------


def test_masked_form_and_keys():
    assert is_masked_phone("***-***-4242")
    assert not is_masked_phone("+1 555 010 4242")
    assert needs_masking("+1 555 010 4242")
    assert not needs_masking("***-***-4242") and not needs_masking("") and not needs_masking(None)
    for key in ("phone", "Phone_Number", "contactPhone", "mobile", "fax", "tel", "cell"):
        assert is_phone_key(key), key
    for key in ("street", "postal_code", "telemetry", "email", 7):
        assert not is_phone_key(key), key


def test_mask_phone_fields_masks_only_phone_keys_and_is_idempotent():
    address = {"street": "1 Main St", "postal_code": "10001", "phone": "+1 (555) 010-7788", "mobile": "5550109911"}
    masked = mask_phone_fields(address)
    assert masked == {"street": "1 Main St", "postal_code": "10001", "phone": "***-***-7788", "mobile": "***-***-9911"}
    assert mask_phone_fields(masked) == masked
    assert unmasked_phone_keys(address) == ["phone", "mobile"]
    assert unmasked_phone_keys(masked) == []
    assert mask_phone_fields(None) == {}


# --- healthcare -----------------------------------------------------------------------------


def test_patient_copy_masks_every_phone_contact_point(client):
    mrn = f"MRN-PHONE-{secrets.token_hex(4).upper()}"
    body = {
        "resourceType": "Patient",
        "id": mrn,
        "name": [{"family": "Phone", "given": ["Pat"]}],
        "gender": "female",
        "birthDate": "1984-02-29",
        "telecom": [
            {"system": "phone", "value": "+1 555 010 4242"},
            {"system": "sms", "value": "+1 555 010 5353"},
            {"system": "fax", "value": "+1 555 010 6464"},
            {"system": "pager", "value": "+1 555 010 7575"},
            {"system": "email", "value": "pat@example.test"},
        ],
    }
    response = client.post("/healthcare/patients", json=body, headers=auth_headers_for_user(OWNER))
    assert response.status_code == 201, response.text

    for copy in (response.json(), _PATIENT_STORE[mrn]):
        values = {tc["system"]: tc["value"] for tc in copy["telecom"]}
        assert values == {
            "phone": "***-***-4242",
            "sms": "***-***-5353",
            "fax": "***-***-6464",
            "pager": "***-***-7575",
            "email": "pat@example.test",
        }
    for digits in ("4242", "5353", "6464", "7575"):
        assert f"555 010 {digits}" not in response.text


# --- ecommerce ------------------------------------------------------------------------------


def test_checkout_stores_shipping_phone_masked(client, db_session):
    payload = {
        "cart_id": "CART-PHONE-01",
        "customer_id": "CUST-PHONE",
        "customer_email": "phone-shopper@example.test",
        "items": [{"sku": "SKU-ECOM-1001", "product_name": "Headphones", "unit_price": 149.99, "quantity": 1}],
        "shipping_tier": "STANDARD",
        "shipping_address": {
            "recipient_name": "Shopper",
            "street": "1 Main St",
            "city": "NYC",
            "postal_code": "10001",
            "country": "US",
            "phone": "+1 555 010 8686",
        },
        "payment_method": "CREDIT_CARD",
    }
    response = client.post("/ecommerce/checkout", json=payload, headers=auth_headers_for_user(OWNER))
    assert response.status_code == 201, response.text

    row = db_session.get(EcomOrderModel, response.json()["order_id"])
    assert row is not None
    assert row.shipping_address == {
        "recipient_name": "Shopper",
        "street": "1 Main St",
        "city": "NYC",
        "postal_code": "10001",
        "country": "US",
        "phone": "***-***-8686",
    }
