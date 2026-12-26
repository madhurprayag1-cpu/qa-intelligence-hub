import pytest
from tests.conftest import SCHEDULE_ANCHOR
from tests.helpers.dates import shift_years


@pytest.mark.requirement("REQ-SEARCH-001")
def test_flight_search_contract(client):
    response = client.get("/search/flights?origin=ATH&destination=SKG")
    assert response.status_code == 200
    flights = response.json()
    assert isinstance(flights, list)
    assert len(flights) >= 1

    first_flight = flights[0]
    expected_keys = {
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
    assert expected_keys.issubset(set(first_flight.keys()))
    assert first_flight["origin"] == "ATH"
    assert first_flight["destination"] == "SKG"


@pytest.mark.requirement("REQ-SEARCH-001")
def test_flight_search_no_results(client):
    response = client.get("/search/flights?origin=BOM&destination=SKG")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.requirement("REQ-SEARCH-001")
def test_flight_search_validation_errors(client):
    # Missing required query params
    resp_missing = client.get("/search/flights")
    assert resp_missing.status_code == 422

    # Invalid airport code length
    resp_invalid = client.get("/search/flights?origin=AT&destination=SKG")
    assert resp_invalid.status_code == 422


def test_list_all_flights(client):
    response = client.get("/flights")
    assert response.status_code == 200
    flights = response.json()
    assert isinstance(flights, list)
    assert len(flights) >= 12


@pytest.mark.requirement("REQ-SEARCH-001")
def test_flight_search_is_scoped_to_requested_calendar_day(client):
    response = client.get("/search/flights?origin=ATH&destination=SKG&travel_date=2026-10-15")
    assert response.status_code == 200
    flights = response.json()
    assert flights
    assert all(item["departure_time"].startswith("2026-10-15") for item in flights)


def test_flight_search_has_next_day_and_long_range_future_coverage(client):
    from datetime import timedelta

    # The schedule window is fixed around SCHEDULE_ANCHOR (frozen migrations),
    # not around the day the tests run.
    today = SCHEDULE_ANCHOR
    for offset_days in (1, 365, 730, 1095):
        travel_date = shift_years(today, 3) if offset_days == 1095 else today + timedelta(days=offset_days)
        response = client.get(f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date.isoformat()}")
        assert response.status_code == 200
        flights = response.json()
        assert len(flights) >= 2, f"No schedule coverage for {travel_date}"
        assert all(item["departure_time"].startswith(travel_date.isoformat()) for item in flights)


def test_flight_search_has_historical_coverage(client):
    from datetime import timedelta

    today = SCHEDULE_ANCHOR
    for offset_days in (365, 730):
        travel_date = today - timedelta(days=offset_days)
        response = client.get(f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date.isoformat()}")
        assert response.status_code == 200
        flights = response.json()
        assert len(flights) >= 2, f"No historical schedule coverage for {travel_date}"
        assert all(item["departure_time"].startswith(travel_date.isoformat()) for item in flights)


def test_flight_search_outside_seeded_future_window_is_empty(client):
    from datetime import timedelta

    from app.db.seed_flights import rolling_schedule_window

    # Past the end of both the frozen migration window and the rolling seed
    # window (tomorrow .. today + ROLLING_SCHEDULE_DAYS).
    last_seeded = max(shift_years(SCHEDULE_ANCHOR, 3), rolling_schedule_window()[1])
    travel_date = last_seeded + timedelta(days=1)
    response = client.get(f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date.isoformat()}")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.requirement("REQ-SEARCH-001")
@pytest.mark.parametrize("path", ["/search/flights", "/flights/search"])
def test_last_calendar_date_is_a_client_error(client, path):
    # The search covers one whole day and 9999-12-31 has no next day.
    response = client.get(f"{path}?origin=ATH&destination=SKG&travel_date=9999-12-31")
    assert response.status_code == 422
    assert response.json() == {
        "detail": [
            {
                "loc": ["query", "travel_date"],
                "msg": "travel_date must be before 9999-12-31",
                "type": "value_error.out_of_range",
            }
        ]
    }


@pytest.mark.requirement("REQ-SEARCH-001")
@pytest.mark.parametrize("path", ["/search/flights", "/flights/search"])
@pytest.mark.parametrize("travel_date", ["0001-01-01", "9999-12-30"])
def test_first_and_last_searchable_dates_are_empty_not_an_error(client, path, travel_date):
    response = client.get(f"{path}?origin=ATH&destination=SKG&travel_date={travel_date}")
    assert response.status_code == 200, response.text
    assert response.json() == []
