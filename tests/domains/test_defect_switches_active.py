"""Every active defect switch changes the answer; the planned ones say that they are not active yet.

The registries list 29 switches. 27 are active: with ``X-Simulate-Defect`` the same request gets
a different answer, checked here through the API, one request without the header and one with it.
The other 2 are planned: no code reads them, so their catalog text must say so.
"""

import secrets
from decimal import Decimal

import pytest

from app.domains.airline.defects import DEFECT_REGISTRY as AIRLINE_DEFECT_REGISTRY
from app.models.ecommerce import EcomProductModel
from app.models.flight import Flight
from app.routers.telecom import reset_telecom_store
from domains.airline.knowledge import AIRLINE_KNOWLEDGE_DOCS
from domains.ecommerce.defects import ECOMMERCE_DEFECT_REGISTRY
from domains.ecommerce.factories import ProductFactory
from domains.ecommerce.knowledge import get_ecommerce_knowledge_docs
from domains.fintech.defects import FINTECH_DEFECT_REGISTRY
from domains.fintech.factories import AccountFactory, FraudAnomalyFactory, TransferFactory
from domains.fintech.knowledge import FINTECH_KNOWLEDGE_DOCS
from domains.fintech.models import KYCTier
from domains.healthcare.defects import HEALTHCARE_DEFECT_REGISTRY
from domains.healthcare.factories import AppointmentFactory, PatientFactory
from domains.healthcare.knowledge import HEALTHCARE_KNOWLEDGE_DOCS
from domains.telecom.defects import TELECOM_DEFECT_REGISTRY
from domains.telecom.domain_pack import telecom_domain_pack
from domains.telecom.factories import CDRFactory, SubscriberFactory
from domains.telecom.knowledge import TELECOM_KNOWLEDGE_DOCS
from domains.telecom.models import RatingZone, SubscriptionStatus
from tests.conftest import auth_headers
from tests.helpers.flights import not_departed

OWNER = auth_headers()
ADMIN = auth_headers("admin@qahub.io")
UNAUTHORIZED_ROLE = {"X-User-Role": "unauthorized"}
SKU = "SKU-ECOM-1001"

PLANNED = {
    "DEF-HC-005": (HEALTHCARE_DEFECT_REGISTRY["RAG_UNGROUNDED_CLINICAL_INTERACTION"], "healthcare"),
    "DEF-FT-005": (FINTECH_DEFECT_REGISTRY["RAG_UNGROUNDED_FINANCIAL_ADVICE"], "fintech"),
}


def _all_switches() -> list[str]:
    """The airline and telecom registries are keyed by the switch value; the others carry a code."""
    coded = [d.code for registry in (HEALTHCARE_DEFECT_REGISTRY, FINTECH_DEFECT_REGISTRY) for d in registry.values()]
    keyed = [*AIRLINE_DEFECT_REGISTRY, *ECOMMERCE_DEFECT_REGISTRY, *TELECOM_DEFECT_REGISTRY]
    return coded + [str(getattr(key, "value", key)) for key in keyed]


def _seed_index() -> int:
    return 400_000 + secrets.randbelow(500_000)


@pytest.fixture
def api(client, db_session):
    """``call(method, path, defect=None, json=None, extra=None)``, plus the rows the scenarios need."""

    def call(method, path, *, defect=None, json=None, extra=None):
        headers = {**OWNER, **(extra or {}), **({"X-Simulate-Defect": defect} if defect else {})}
        return client.request(method, path, json=json, headers=headers)

    def restock():
        db_session.expire_all()
        for product in ProductFactory.build_catalog():
            row = db_session.get(EcomProductModel, product.sku)
            if row is not None:
                row.stock_quantity = product.stock_quantity
                row.price = Decimal(str(product.price))
                row.is_active = product.is_active
        db_session.commit()

    bookable = (Flight.active.is_(True), Flight.available_seats > 5, not_departed())
    flight = db_session.query(Flight).filter(*bookable).order_by(Flight.departure_time, Flight.id).first()
    flight_id, seats, price = flight.id, flight.available_seats, float(flight.base_price)

    def set_seats(count):
        db_session.expire_all()
        db_session.get(Flight, flight_id).available_seats = count
        db_session.commit()

    call.flight_id, call.price, call.set_seats = flight_id, price, set_seats
    restock()
    reset_telecom_store()
    yield call
    set_seats(seats)
    restock()
    reset_telecom_store()


# --- One scenario per switch: fresh data, one request, the part of the answer that matters ---


def _book(api, defect=None):
    body = {
        "flight_id": api.flight_id,
        "passenger_name": "Switch Tester",
        "passenger_email": "switch@example.com",
        "seats": 2,
    }
    return api("POST", "/bookings", json=body, defect=defect)


def _overbooking(api, defect):
    api.set_seats(0)
    return _book(api, defect).status_code


def _calculation_drift(api, defect):
    return _book(api, defect).json()["total_amount"] == round(api.price * 2, 2)


def _stale_inventory(api, defect):
    flights = api("GET", "/search/flights?origin=ATH&destination=SKG", defect=defect).json()
    assert flights
    return all(flight["available_seats"] == 999 for flight in flights)


def _gateway_timeout(api, defect):
    booking_id = _book(api).json()["id"]
    return api("POST", "/payments", json={"booking_id": booking_id, "method": "CREDIT_CARD"}, defect=defect).status_code


def _schema_violation(api, defect):
    booking_id = _book(api).json()["id"]
    return "passenger_email" in api("GET", f"/bookings/{booking_id}", defect=defect).json()


def _ssn_exposure(api, defect):
    resp = api("POST", "/healthcare/patients", json=PatientFactory.build_phi_leak_vulnerable(), defect=defect)
    return resp.json()["ssn_masked"].startswith("***-**-")


def _fhir_schema(api, defect):
    body = PatientFactory.build_invalid_missing_name()
    return api("POST", "/healthcare/patients", json=body, defect=defect).status_code


def _double_booking(api, defect):
    base = AppointmentFactory.build(
        patient_id="MRN-HC-7001",
        practitioner_id=f"PRAC-{secrets.token_hex(4)}",
        start_time="2027-11-01T09:00:00",
        duration_minutes=30,
    )
    assert api("POST", "/healthcare/appointments", json=base).status_code == 201
    clash = AppointmentFactory.build_conflicting_slot(base_appointment=base, new_patient_id="MRN-HC-7002")
    return api("POST", "/healthcare/appointments", json=clash, defect=defect).status_code


def _dosage(api, defect):
    body = {
        "patient_id": "MRN-HC-8001",
        "drug_name": "Ceftriaxone",
        "patient_weight_kg": 12.5,
        "recommended_mg_per_kg": 15.0,
    }
    return api("POST", "/healthcare/dosage/calculate", json=body, defect=defect).json()["single_dose_mg"]


def _patient_idor(api, defect):
    patient = PatientFactory.build_fhir_patient()
    assert api("POST", "/healthcare/patients", json=patient).status_code == 201
    path = f"/healthcare/patients/{patient['id']}"
    return api("GET", path, extra=UNAUTHORIZED_ROLE, defect=defect).status_code


def _transfer(api, defect, *, balance, amount, tier):
    index = _seed_index()
    source = AccountFactory.build(balance=balance, kyc_tier=tier, index=index)
    target = AccountFactory.build(balance=100.0, index=index + 1)
    for account in (source, target):
        assert api("POST", "/fintech/accounts", json=account.model_dump()).status_code == 201
    body = TransferFactory.build_transfer_payload(
        source_account_id=source.account_id, destination_account_id=target.account_id, amount=amount
    )
    return api("POST", "/fintech/transfers", json=body, defect=defect)


def _double_debit(api, defect):
    resp = _transfer(api, defect, balance=1000.0, amount=600.0, tier=KYCTier.TIER_2_VERIFIED)
    return resp.json()["source_new_balance"]


def _kyc_limit(api, defect):
    return _transfer(api, defect, balance=20000.0, amount=5000.0, tier=KYCTier.TIER_1_BASIC).status_code


def _fx_rounding(api, defect):
    body = {"from_currency": "USD", "to_currency": "EUR", "amount": 1000.0}
    return api("POST", "/fintech/exchange/calculate", json=body, defect=defect).json()["converted_amount"]


def _fraud_velocity(api, defect):
    body = FraudAnomalyFactory.build_velocity_spike_request().model_dump()
    return api("POST", "/fintech/fraud/evaluate", json=body, defect=defect).json()["action"] == "ALLOW"


def _account_idor(api, defect):
    account = AccountFactory.build(index=_seed_index())
    assert api("POST", "/fintech/accounts", json=account.model_dump()).status_code == 201
    path = f"/fintech/accounts/{account.account_id}"
    return api("GET", path, extra=UNAUTHORIZED_ROLE, defect=defect).status_code


def _checkout(api, defect=None, *, unit_price=149.99, quantity=1, **fields):
    body = {
        "cart_id": f"CART-{secrets.token_hex(4)}",
        "customer_id": "CUST-1001",
        "customer_email": "shopper@example.com",
        "items": [{"sku": SKU, "product_name": "Headphones", "unit_price": unit_price, "quantity": quantity}],
        "shipping_tier": "STANDARD",
        "shipping_address": {
            "recipient_name": "Shopper",
            "street": "1 Main St",
            "city": "NYC",
            "state": "NY",
            "postal_code": "10001",
            "country": "US",
        },
        "payment_method": "CREDIT_CARD",
        **fields,
    }
    return api("POST", "/ecommerce/checkout", json=body, defect=defect)


def _put_product(api, sku, **fields):
    body = {"sku": sku, "name": "Switch item", "category": "ELECTRONICS", "weight_kg": 0.5, **fields}
    assert api("POST", "/ecommerce/products", json=body, extra=ADMIN).status_code in (200, 201)


def _oversell(api, defect):
    _put_product(api, SKU, price=149.99, stock_quantity=2, is_active=True)
    return _checkout(api, defect, quantity=5).status_code


def _promo_stacking(api, defect):
    return _checkout(api, defect, promo_code="SUMMER20").json()["total_amount"] < 10


def _price_tampering(api, defect):
    return _checkout(api, defect, unit_price=0.99, client_asserted_total=0.99).status_code


def _order_state(api, defect):
    order_id = _checkout(api).json()["order_id"]
    path = f"/ecommerce/orders/{order_id}/status"
    return api("PUT", path, json={"status": "DELIVERED"}, defect=defect).status_code


def _stale_cart(api, defect):
    sku = "SKU-ECOM-DISCONTINUED"
    _put_product(api, sku, price=25.0, stock_quantity=0, is_active=False)
    item = {"sku": sku, "product_name": "Switch item", "unit_price": 25.0, "quantity": 1}
    body = {"items": [item], "shipping_tier": "STANDARD"}
    return api("POST", "/ecommerce/cart/validate", json=body, defect=defect).status_code


def _double_refund(api, defect):
    order_id = _checkout(api).json()["order_id"]
    body = {"return_id": f"RET-{secrets.token_hex(6)}", "order_id": order_id, "amount": 75.0}
    assert api("POST", "/ecommerce/refunds", json=body).status_code == 201
    return api("POST", "/ecommerce/refunds", json=body, defect=defect).status_code


def _subscriber(api, **fields):
    reset_telecom_store()  # it remembers rated records, and both requests of a scenario rate the same usage
    subscriber = SubscriberFactory.build(20, **fields)
    body = subscriber.model_dump(mode="json")
    assert api("POST", "/telecom/subscribers", json=body).status_code in (200, 201)
    return subscriber


def _rate(api, cdr, defect=None):
    return api("POST", "/telecom/cdr/rate", json={"cdr": cdr.model_dump(mode="json")}, defect=defect)


def _sim_swap(api, defect):
    msisdn = _subscriber(api, status=SubscriptionStatus.ACTIVE).msisdn
    body = {"new_iccid": "8931099999999999999", "new_imsi": "310260999999999"}
    return api("POST", f"/telecom/subscribers/{msisdn}/sim-swap", json=body, defect=defect).json()["twin_sim_active"]


def _data_overage(api, defect):
    msisdn = _subscriber(api, plan_id="PLAN-PREPAID-STARTER", balance=100.0).msisdn
    cdr = CDRFactory.build_data_cdr(_seed_index(), msisdn=msisdn, mb_transferred=50.0)
    return _rate(api, cdr, defect).json()["rated_amount"] >= 20  # 50 MB cost at most 1 dollar


def _roaming(api, defect):
    msisdn = _subscriber(api, roaming_allowed=False, balance=50.0).msisdn
    cdr = CDRFactory.build_voice_cdr(_seed_index(), msisdn=msisdn, zone=RatingZone.ROAMING_ZONE_1, duration_seconds=120)
    return _rate(api, cdr, defect).status_code


def _double_billing(api, defect):
    msisdn = _subscriber(api, balance=100.0).msisdn
    cdr = CDRFactory.build_voice_cdr(_seed_index(), msisdn=msisdn, duration_seconds=180)
    assert _rate(api, cdr).status_code == 200
    return _rate(api, cdr, defect).status_code


def _subscriber_state(api, defect):
    msisdn = _subscriber(api, status=SubscriptionStatus.CANCELLED).msisdn
    path = f"/telecom/subscribers/{msisdn}/status"
    return api("POST", path, json={"target_status": SubscriptionStatus.ACTIVE.value}, defect=defect).status_code


def _pii_log(api, defect):
    msisdn = _subscriber(api).msisdn
    return "_diagnostic_trace" in api("GET", f"/telecom/subscribers/{msisdn}", defect=defect).json()


# switch: (scenario, answer without the header, answer with it)
ACTIVE = {
    "OVERBOOKING_RACE": (_overbooking, 409, 201),
    "CALCULATION_DRIFT": (_calculation_drift, True, False),
    "STALE_INVENTORY": (_stale_inventory, False, True),
    "UPSTREAM_GATEWAY_TIMEOUT": (_gateway_timeout, 201, 504),
    "SCHEMA_CONTRACT_VIOLATION": (_schema_violation, True, False),
    "DEF-HC-001": (_ssn_exposure, True, False),
    "DEF-HC-002": (_fhir_schema, 422, 201),
    "DEF-HC-003": (_double_booking, 409, 201),
    "DEF-HC-004": (_dosage, 187.5, 180.0),
    "DEF-HC-006": (_patient_idor, 403, 200),
    "DEF-FT-001": (_double_debit, 400.0, -200.0),
    "DEF-FT-002": (_fx_rounding, 916.89, 916.0),
    "DEF-FT-003": (_kyc_limit, 422, 201),
    "DEF-FT-004": (_fraud_velocity, False, True),
    "DEF-FT-006": (_account_idor, 403, 200),
    "DEF-EC-001": (_oversell, 409, 201),
    "DEF-EC-002": (_promo_stacking, False, True),
    "DEF-EC-003": (_price_tampering, 400, 201),
    "DEF-EC-004": (_order_state, 422, 200),
    "DEF-EC-005": (_stale_cart, 400, 200),
    "DEF-EC-006": (_double_refund, 409, 201),
    "DEF-TC-001": (_sim_swap, False, True),
    "DEF-TC-002": (_data_overage, False, True),
    "DEF-TC-003": (_roaming, 403, 200),
    "DEF-TC-004": (_double_billing, 409, 200),
    "DEF-TC-005": (_subscriber_state, 422, 200),
    "DEF-TC-006": (_pii_log, False, True),
}


def test_every_registry_switch_is_either_active_or_planned():
    switches = _all_switches()
    assert len(switches) == len(set(switches)) == 29
    assert len(ACTIVE) == 27
    assert sorted([*ACTIVE, *PLANNED]) == sorted(switches)


@pytest.mark.parametrize("switch", ACTIVE)
def test_active_switch_changes_the_answer(api, switch):
    scenario, normal, simulated = ACTIVE[switch]
    assert normal != simulated
    assert scenario(api, None) == normal
    assert scenario(api, switch) == simulated


@pytest.mark.parametrize("code", PLANNED)
def test_planned_switch_does_not_change_the_answer(api, code):
    definition, domain = PLANNED[code]
    assert definition.affected_endpoint == "POST /ai/rag/query"
    question = {"question": "Which rules apply to a payment or a dosage?", "domain": domain, "min_score": 0.0}
    normal, by_code, by_id = (
        api("POST", "/ai/rag/query", json=question, defect=value) for value in (None, code, definition.id)
    )
    assert normal.status_code == 200, normal.text
    for simulated in (by_code, by_id):
        assert simulated.status_code == 200
        for key in ("answer", "refusal", "citations", "similarity_scores"):
            assert simulated.json()[key] == normal.json()[key], key


@pytest.mark.parametrize("code", PLANNED)
def test_planned_switch_says_that_it_is_not_active(api, code):
    definition, domain = PLANNED[code]
    assert definition.code == code
    listed = next(d for d in api("GET", f"/{domain}/defects").json() if d["id"] == definition.id)
    for field in ("description", "how_to_reproduce"):
        assert listed[field].startswith("Planned, not active"), field


def test_no_active_switch_is_marked_as_planned():
    texts = [
        (getattr(d, "code", d), str(getattr(d, "description", d)) + str(getattr(d, "how_to_reproduce", "")))
        for registry in (
            AIRLINE_DEFECT_REGISTRY,
            HEALTHCARE_DEFECT_REGISTRY,
            FINTECH_DEFECT_REGISTRY,
            ECOMMERCE_DEFECT_REGISTRY,
            TELECOM_DEFECT_REGISTRY,
        )
        for d in registry.values()
    ]
    assert sorted(code for code, text in texts if "Planned, not active" in text) == sorted(PLANNED)


OUTSIDE_STANDARDS = (
    *("PCI DSS", "NDC", "ISO 20022", "AML", "HIPAA", "FHIR"),
    *("3GPP", "CPNI", "GDPR", "GSMA", "Wayfair", "FTC", "SSUTA"),
)
CLAIMS = (
    *("adheres strictly", "strictly adhere", "engine implements", "strictly implements"),
    *("complies with", "in compliance with", "in accordance with"),
)
ALL_SAMPLE_DOCS = [
    *AIRLINE_KNOWLEDGE_DOCS,
    *FINTECH_KNOWLEDGE_DOCS,
    *HEALTHCARE_KNOWLEDGE_DOCS,
    *TELECOM_KNOWLEDGE_DOCS,
    *get_ecommerce_knowledge_docs(),
]
DOCS_NAMING_A_STANDARD = [d for d in ALL_SAMPLE_DOCS if any(s in d["text"] for s in OUTSIDE_STANDARDS)]


def test_every_pack_has_sample_text_that_names_a_standard():
    prefixes = {d["document_id"].split("-")[0] for d in DOCS_NAMING_A_STANDARD}
    assert prefixes == {"AIRLINE", "FINTECH", "HEALTHCARE", "TELECOM", "ECOMMERCE"}


@pytest.mark.parametrize("doc", DOCS_NAMING_A_STANDARD, ids=lambda d: d["document_id"])
def test_sample_text_that_names_a_standard_is_marked_as_synthetic(doc):
    assert doc["text"].startswith("Synthetic policy text"), doc["text"][:80]
    assert [claim for claim in CLAIMS if claim in doc["text"]] == []


@pytest.mark.parametrize(
    "doc",
    [*HEALTHCARE_KNOWLEDGE_DOCS, *TELECOM_KNOWLEDGE_DOCS, *get_ecommerce_knowledge_docs()],
    ids=lambda d: d["document_id"],
)
def test_every_care_telecom_and_shop_policy_is_marked_as_synthetic(doc):
    """These read like rules of a real provider (doses, tariffs, refunds), also where they name no standard."""
    assert doc["text"].startswith("Synthetic policy text"), doc["text"][:80]


def test_metadata_names_outside_standards_as_sample_topics_only():
    values = [telecom_domain_pack.metadata["regulatory_standards"]]
    values += [
        d["metadata"][key]
        for d in ALL_SAMPLE_DOCS
        for key in ("standard", "standards", "compliance")
        if key in d["metadata"]
    ]
    named = [str(v) for v in values if any(s in str(v) for s in OUTSIDE_STANDARDS)]
    assert len(named) == 6
    assert [v for v in named if "sample topic" not in v] == []


@pytest.mark.parametrize(
    ("domain", "question", "source"),
    [
        ("healthcare", "Does the healthcare system comply with HIPAA privacy rules?", "HEALTHCARE-HIPAA-01"),
        ("healthcare", "Which HL7 FHIR schemas does the clinical exchange use?", "HEALTHCARE-FHIR-01"),
    ],
)
def test_the_demo_answer_about_a_standard_reads_as_sample_text(api, domain, question, source):
    answer = api("POST", "/ai/rag/query", json={"question": question, "domain": domain}).json()
    assert source in str(answer["citations"])
    assert "Synthetic policy text" in answer["answer"]
    assert [claim for claim in CLAIMS if claim in answer["answer"]] == []
