"""The offset of the Healthcare and Telecom list routes.

An offset above the largest value the database can hold (a signed 64-bit
integer) answers 422, not a server error. The largest value itself is an empty
page, and the published parameter does not change.
"""

import pytest

from app.routers.telecom import reset_telecom_store
from domains.telecom.factories import SubscriberFactory
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
MAX_DATABASE_OFFSET = 2**63 - 1
MSISDN = SubscriberFactory.build(7391).msisdn

PATHS = {
    "/healthcare/patients": "Number of items to skip before the first returned item.",
    "/healthcare/observations": "Number of items to skip before the first returned item.",
    "/healthcare/appointments": "Number of items to skip before the first returned item.",
    "/telecom/subscribers/{msisdn}/cdrs": "Number of records to skip.",
}


@pytest.fixture(autouse=True)
def telecom_line(client):
    reset_telecom_store()
    created = client.post(
        "/telecom/subscribers", json=SubscriberFactory.build(7391).model_dump(mode="json"), headers=OWNER
    )
    assert created.status_code == 201, created.text
    yield
    reset_telecom_store()


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("offset", [MAX_DATABASE_OFFSET + 1, 10**40], ids=["one_too_many", "huge"])
def test_offset_the_database_cannot_hold_is_422(client, path, offset):
    response = client.get(path.format(msisdn=MSISDN), headers=OWNER, params={"offset": offset})

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize("path", PATHS)
def test_the_largest_offset_is_an_empty_page(client, path):
    response = client.get(path.format(msisdn=MSISDN), headers=OWNER, params={"offset": MAX_DATABASE_OFFSET})

    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.parametrize("path, description", PATHS.items())
def test_published_offset_parameter_is_unchanged(client, path, description):
    parameters = client.get("/openapi.json").json()["paths"][path]["get"]["parameters"]

    offset = next(p for p in parameters if p["name"] == "offset")
    assert offset == {
        "name": "offset",
        "in": "query",
        "required": False,
        "description": description,
        "schema": {
            "type": "integer",
            "minimum": 0,
            "default": 0,
            "title": "Offset",
            "description": description,
        },
    }
