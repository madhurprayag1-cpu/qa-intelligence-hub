"""Typed response contract for the flights and bookings routers (roadmap P2-11).

GET /flights, GET /flights/search, GET /bookings/ancillaries/catalog and
GET /bookings/{booking_id} declare a Pydantic ``response_model`` so the OpenAPI
breaking-change gate (qa-engine/openapi_diff.py) can see their shapes.

Typing must not change what clients receive. Besides the OpenAPI ``$ref``, the
tests call each handler directly and require the HTTP response bytes to equal
what FastAPI sent while the route had no response_model (``jsonable_encoder``
+ ``JSONResponse``): no key dropped, renamed, reordered or added.

GET /flights and GET /flights/search keep their two different shapes (the
list view nests airline and airports; search returns codes), both typed.
"""

import asyncio
import secrets
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.core.auth import User
from app.core.timeutil import as_naive_utc
from app.main import app
from app.models.booking import Booking
from app.models.flight import Flight
from app.routers import bookings, flights
from tests.conftest import auth_headers_for_user

# (method, path, component the 200 response references, is a list)
TYPED_ROUTES = [
    ("get", "/flights", "FlightListItem", True),
    ("get", "/flights/search", "FlightSearchResult", True),
    ("get", "/bookings/ancillaries/catalog", "AncillaryCatalog", False),
    ("get", "/bookings/{booking_id}", "BookingResponse", False),
]


def _success_schema(path, method):
    spec = app.openapi()
    return spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]


def _as_naive_columns(value):
    """``value`` with every datetime as naive UTC: what the columns returned before they became
    timestamptz (P2-7). The untyped route sent naive text; the API still does."""
    if isinstance(value, datetime):
        return as_naive_utc(value)
    if isinstance(value, dict):
        return {key: _as_naive_columns(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_as_naive_columns(item) for item in value]
    return value


def _legacy_body(raw) -> bytes:
    """The bytes FastAPI sent for ``raw`` while the route had no response_model."""
    return JSONResponse(jsonable_encoder(_as_naive_columns(raw))).body


def _fake_request(defect=None):
    headers = {"x-simulate-defect": defect} if defect else {}
    return SimpleNamespace(headers=headers, query_params={}, state=SimpleNamespace(), url=SimpleNamespace(path="/"))


@pytest.mark.parametrize("method,path,component,is_list", TYPED_ROUTES)
def test_route_success_response_references_its_model(method, path, component, is_list):
    schema = _success_schema(path, method)
    if is_list:
        assert schema["type"] == "array", schema
    holder = schema["items"] if is_list else schema
    assert holder.get("$ref") == f"#/components/schemas/{component}", schema


def test_every_flights_and_bookings_get_route_is_typed():
    spec = app.openapi()
    untyped = []
    for path, item in spec["paths"].items():
        if not path.startswith(("/flights", "/bookings")):
            continue
        for method, operation in item.items():
            ok = next((s for s in ("200", "201") if s in operation["responses"]), None)
            schema = operation["responses"][ok]["content"]["application/json"]["schema"]
            if schema == {} or (schema.get("type") == "object" and "$ref" not in schema and "properties" not in schema):
                untyped.append(f"{method.upper()} {path}")
    assert untyped == []


def test_flight_list_schema_nests_airline_and_airports():
    components = app.openapi()["components"]["schemas"]
    item = components["FlightListItem"]["properties"]
    assert list(item) == [
        "id",
        "flight_number",
        "airline",
        "origin",
        "destination",
        "departure_time",
        "arrival_time",
        "duration_minutes",
        "total_seats",
        "available_seats",
        "base_price",
        "active",
    ]
    assert item["airline"] == {"$ref": "#/components/schemas/FlightAirlineRef"}
    assert item["origin"] == {"$ref": "#/components/schemas/FlightAirportRef"}
    assert list(components["FlightAirlineRef"]["properties"]) == ["code", "name"]
    assert list(components["FlightAirportRef"]["properties"]) == ["code", "name", "city"]


# ---------------------------------------------------------------------------
# Real responses: same bytes as the untyped route sent
# ---------------------------------------------------------------------------


def test_flight_list_bytes_unchanged(client, db_session):
    response = client.get("/flights")
    assert response.status_code == 200
    assert response.json(), "GET /flights returned no rows to compare"
    assert response.content == _legacy_body(flights.list_flights(db_session))


@pytest.mark.parametrize("defect", [None, "STALE_INVENTORY"])
def test_flight_search_alias_bytes_unchanged(client, db_session, defect):
    headers = {"X-Simulate-Defect": defect} if defect else {}
    response = client.get("/flights/search", params={"origin": "ATH", "destination": "SKG"}, headers=headers)
    assert response.status_code == 200
    assert response.json(), "alias search returned no flights to compare"
    raw = flights.search_flights_alias(_fake_request(defect), "ATH", "SKG", None, db_session)
    assert response.content == _legacy_body(raw)


def test_ancillary_catalog_bytes_unchanged(client):
    response = client.get("/bookings/ancillaries/catalog")
    assert response.status_code == 200
    assert response.content == _legacy_body(asyncio.run(bookings.get_ancillaries_catalog()))
    assert set(response.json()["baggage"][0]) == {"id", "name", "price", "unit"}


@pytest.fixture
def owned_booking(client, db_session):
    owner = User(
        id=97000 + secrets.randbelow(900),
        email=f"typed-{secrets.token_hex(3)}@example.com",
        name="Typed Booker",
        role="passenger",
    )
    headers = auth_headers_for_user(owner)
    flight_id = db_session.execute(
        select(Flight.id).where(Flight.active.is_(True), Flight.available_seats >= 2).order_by(Flight.id).limit(1)
    ).scalar_one()
    created = client.post(
        "/bookings",
        headers=headers,
        json={
            "flight_id": flight_id,
            "passenger_name": "Typed Booker",
            "passenger_email": owner.email,
            "seats": 1,
            "ancillaries": {"baggage_tier": 1, "seat_preference": "WINDOW_AISLE", "meal_preference": "VEGAN"},
        },
    )
    assert created.status_code == 201, created.text
    return owner, headers, created.json()["id"]


def test_booking_by_id_bytes_unchanged(client, db_session, owned_booking):
    owner, headers, booking_id = owned_booking
    response = client.get(f"/bookings/{booking_id}", headers=headers)
    assert response.status_code == 200
    db_session.expire_all()
    raw = bookings.get_booking_by_id(booking_id, _fake_request(), owner, db_session)
    assert response.content == _legacy_body(raw)
    assert db_session.get(Booking, booking_id) is not None


def test_booking_schema_violation_defect_still_bypasses_the_model(client, owned_booking):
    """SCHEMA_CONTRACT_VIOLATION must keep sending its broken body (string id, no email)."""
    _, headers, booking_id = owned_booking
    response = client.get(
        f"/bookings/{booking_id}", headers={**headers, "X-Simulate-Defect": "SCHEMA_CONTRACT_VIOLATION"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(booking_id)
    assert "passenger_email" not in body
