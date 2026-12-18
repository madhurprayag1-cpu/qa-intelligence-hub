"""Fixtures shared by the resilience suite (none of them is autouse)."""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def api():
    # The UnhandledErrorMiddleware turns route errors into the JSON 500 the
    # browser sees; never re-raise server errors into the test.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
