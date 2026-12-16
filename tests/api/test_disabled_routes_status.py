"""Routes turned off in production answer 403, not 503.

POST /auth/login (demo login), POST /bookings and POST /payments (for anyone
but the demo passenger) are turned off when ENVIRONMENT is production. 403 says
"this action is turned off here"; 503 wrongly told clients to try again later.

The public-demo middleware already answers 403 for these POSTs on a production
runtime, so these tests switch the middleware off to reach the route's own
check (defence in depth for a deployment that runs without the middleware).
"""

import pytest

from app.core import production_safety
from app.core.config import settings
from app.main import app
from tests.conftest import authenticated


@pytest.fixture
def production_routes_only(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(production_safety, "is_production_runtime", lambda: False)


def test_demo_login_is_turned_off_with_403(client, production_routes_only):
    response = client.post("/auth/login", json={"email": "qa@qahub.io", "password": "anything"})

    assert response.status_code == 403
    assert response.json() == {"detail": "Demo authentication is disabled in production"}


def test_booking_is_turned_off_with_403(client, production_routes_only):
    body = {"flight_id": 1, "passenger_name": "Turned Off", "passenger_email": "off@qahub.io", "seats": 1}
    with authenticated(client, "qa@qahub.io"):
        response = client.post("/bookings", json=body)

    assert response.status_code == 403
    assert response.json() == {"detail": "Booking is disabled until production authentication is configured"}


def test_payment_is_turned_off_with_403(client, production_routes_only):
    with authenticated(client, "qa@qahub.io"):
        response = client.post("/payments", json={"booking_id": 1, "method": "CASH"})

    assert response.status_code == 403
    assert response.json() == {"detail": "Payments are disabled until production authentication is configured"}


@pytest.mark.parametrize(
    ("path", "method"),
    [("/auth/login", "post"), ("/bookings", "post"), ("/payments", "post")],
)
def test_turned_off_answer_is_documented_as_403(path, method):
    responses = app.openapi()["paths"][path][method]["responses"]

    assert "403" in responses
    assert "503" not in responses
