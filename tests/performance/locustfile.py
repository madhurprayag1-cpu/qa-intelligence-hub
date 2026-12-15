"""Locust performance scenario for the QA Intelligence Hub SUT.

Simulates synthetic passenger journeys (flight search, ancillary catalog,
booking + payment) and release quality-gate evaluation. Used by the nightly
performance smoke workflow (.github/workflows/nightly-performance.yml); the
results are checked against .qa/perf-thresholds.json by qa-engine/perf_gate.py.

All data is synthetic. The passenger token comes from the server-issued
/auth/demo-session endpoint. POST /quality-gate/evaluate needs a QA or release
staff token (roadmap P1-6), so the scenario also signs in the synthetic demo QA
account (public demo identity from backend/app/core/auth.py; /auth/login only
works on a local SUT and is disabled in production).
"""

import random
from datetime import date, timedelta

from locust import HttpUser, between, task

# Routes that have seeded schedules (backend/app/db/seed_flights.py). Routes
# without flights would only measure the empty-result path.
SEEDED_ROUTES = (
    ("ATH", "SKG"),
    ("SKG", "ATH"),
    ("LHR", "JFK"),
    ("JFK", "LHR"),
    ("LHR", "FRA"),
    ("FRA", "LHR"),
)
SEARCH_HORIZON_DAYS = 30
PAYMENT_METHOD = "CREDIT_CARD"
# Synthetic demo QA account (DEMO_USERS in backend/app/core/auth.py), not a secret.
DEMO_QA_LOGIN = {"email": "qa@qahub.io", "password": "qa123"}  # gitleaks:allow


class AviationPassengerUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        self.flight_ids: list[int] = []
        self.auth_headers: dict[str, str] = {}
        self.staff_headers: dict[str, str] = {}
        with self.client.post(
            "/auth/demo-session", name="/auth/demo-session [POST]", catch_response=True
        ) as response:
            if response.status_code == 200:
                token = response.json().get("access_token")
                self.auth_headers = {"Authorization": f"Bearer {token}"}
                response.success()
            else:
                response.failure(f"Demo session failed: {response.status_code}")
        with self.client.post(
            "/auth/login", json=DEMO_QA_LOGIN, name="/auth/login [POST]", catch_response=True
        ) as response:
            if response.status_code == 200:
                token = response.json().get("access_token")
                self.staff_headers = {"Authorization": f"Bearer {token}"}
                response.success()
            else:
                response.failure(f"QA staff login failed: {response.status_code}")

    @task(5)
    def search_flights(self):
        origin, destination = random.choice(SEEDED_ROUTES)
        travel_date = date.today() + timedelta(days=random.randint(1, SEARCH_HORIZON_DAYS))
        with self.client.get(
            "/search/flights",
            params={
                "origin": origin,
                "destination": destination,
                "travel_date": travel_date.isoformat(),
            },
            name="/search/flights",
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"Flight search failed: {response.status_code}")
                return
            flights = response.json()
            if not flights:
                response.failure(f"No flights for seeded route {origin}-{destination}")
                return
            self.flight_ids = [f["flight_id"] for f in flights if f.get("available_seats", 0) > 0]
            response.success()

    @task(3)
    def view_ancillary_catalog(self):
        with self.client.get(
            "/bookings/ancillaries/catalog",
            name="/bookings/ancillaries/catalog",
            catch_response=True,
        ) as response:
            if response.status_code == 200:
                response.success()
            else:
                response.failure(f"Ancillary catalog failed: {response.status_code}")

    @task(2)
    def create_and_pay_booking(self):
        if not self.auth_headers or not self.flight_ids:
            return  # nothing to book yet; search_flights fills flight_ids
        booking_payload = {
            "flight_id": random.choice(self.flight_ids),
            "passenger_name": f"Load Passenger {random.randint(1000, 9999)}",
            "passenger_email": f"pax_{random.randint(1000, 9999)}@example.com",
            "seats": 1,
            "payment_method": PAYMENT_METHOD,
            "ancillaries": {"baggage_tier": 1, "seat_preference": "STANDARD"},
        }
        with self.client.post(
            "/bookings",
            json=booking_payload,
            headers=self.auth_headers,
            name="/bookings [POST]",
            catch_response=True,
        ) as response:
            if response.status_code != 201:
                response.failure(f"Booking creation failed: {response.status_code}")
                return
            booking_id = response.json().get("id")
            response.success()

        with self.client.post(
            "/payments",
            json={"booking_id": booking_id, "method": PAYMENT_METHOD},
            headers=self.auth_headers,
            name="/payments [POST]",
            catch_response=True,
        ) as response:
            if response.status_code == 201:
                response.success()
            else:
                response.failure(f"Payment failed: {response.status_code}")

    @task(1)
    def evaluate_quality_gate_signal(self):
        payload = {
            "policy_name": "PRODUCTION_STRICT",
            "total_tests": 152,
            "passed_tests": 152,
            "failed_tests": 0,
            "critical_defects": 0,
            "contract_failures": 0,
            "rag_groundedness_score": 0.95,
        }
        with self.client.post(
            "/quality-gate/evaluate",
            json=payload,
            headers=self.staff_headers,
            name="/quality-gate/evaluate [POST]",
            catch_response=True,
        ) as response:
            if response.status_code == 200:
                response.success()
            else:
                response.failure(f"Gate evaluation failed: {response.status_code}")
