"""HTTP tests for GET /flights/search (gap review S7: route had no HTTP test).

/flights/search is a public alias of the canonical /search/flights. These
tests pin the alias to the canonical contract: same results, same validation,
same calendar-day scoping, and engineered defects stay off in production.
"""

from datetime import date, timedelta

import pytest

from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware

SEARCH_KEYS = {
    "flight_id",
    "flight_number",
    "airline",
    "origin",
    "destination",
    "departure_time",
    "arrival_time",
    "duration_minutes",
    "available_seats",
    "base_price",
}


@pytest.fixture
def production_mode(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    yield
    ProductionSafetyMiddleware.reset_rate_limits()


def test_alias_returns_route_scoped_results_with_search_schema(client):
    response = client.get("/flights/search?origin=ATH&destination=SKG")

    assert response.status_code == 200
    flights = response.json()
    assert isinstance(flights, list) and flights
    for flight in flights:
        assert set(flight) == SEARCH_KEYS
        assert flight["origin"] == "ATH"
        assert flight["destination"] == "SKG"
        assert flight["available_seats"] >= 0
        assert flight["base_price"] > 0
        assert flight["arrival_time"] > flight["departure_time"]


def test_alias_matches_canonical_search_exactly(client):
    travel_date = (date.today() + timedelta(days=1)).isoformat()
    for query in (
        "origin=ATH&destination=SKG",
        f"origin=ATH&destination=SKG&travel_date={travel_date}",
        "origin=BOM&destination=SKG",
    ):
        alias = client.get(f"/flights/search?{query}")
        canonical = client.get(f"/search/flights?{query}")
        assert alias.status_code == canonical.status_code == 200
        assert alias.json() == canonical.json(), query


def test_alias_is_case_insensitive_and_sorted_by_departure(client):
    upper = client.get("/flights/search?origin=ATH&destination=SKG").json()
    lower = client.get("/flights/search?origin=ath&destination=skg").json()

    assert lower == upper
    departures = [flight["departure_time"] for flight in upper]
    assert departures == sorted(departures)


def test_alias_scopes_results_to_the_requested_calendar_day(client):
    travel_date = (date.today() + timedelta(days=1)).isoformat()

    response = client.get(f"/flights/search?origin=ATH&destination=SKG&travel_date={travel_date}")

    assert response.status_code == 200
    flights = response.json()
    assert flights, "next-day schedule should have ATH-SKG flights"
    assert all(flight["departure_time"].startswith(travel_date) for flight in flights)


def test_alias_returns_empty_list_for_route_with_no_service(client):
    response = client.get("/flights/search?origin=BOM&destination=SKG")

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    "query, bad_field",
    [
        ("destination=SKG", "origin"),
        ("origin=ATH", "destination"),
        ("origin=AT&destination=SKG", "origin"),
        ("origin=ATHX&destination=SKG", "origin"),
        ("origin=ATH&destination=SKG&travel_date=not-a-date", "travel_date"),
    ],
)
def test_alias_rejects_invalid_query_with_422(client, query, bad_field):
    response = client.get(f"/flights/search?{query}")

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, list)
    assert ["query", bad_field] in [error["loc"] for error in detail]


def test_alias_applies_stale_inventory_defect_only_outside_production(client, production_mode, monkeypatch):
    headers = {"X-Simulate-Defect": "STALE_INVENTORY"}

    prod = client.get("/flights/search?origin=ATH&destination=SKG", headers=headers)
    assert prod.status_code == 200
    assert prod.json()
    assert all(flight["available_seats"] != 999 for flight in prod.json())

    monkeypatch.setattr(settings, "environment", "development")
    hermetic = client.get("/flights/search?origin=ATH&destination=SKG", headers=headers)
    assert hermetic.status_code == 200
    assert hermetic.json()
    assert all(flight["available_seats"] == 999 for flight in hermetic.json())
