"""Session fixtures shared by test modules (import-only).

A test module turns ``_qa_staff_session`` on by importing it: the fixture is
autouse, so it applies to every test of each module that imports it and to no
other module.
"""

import pytest

from tests.conftest import authenticated


@pytest.fixture(autouse=True)
def _qa_staff_session(client):
    """These routes need a QA staff bearer token off Vercel (roadmap P1-6)."""
    with authenticated(client, "qa@qahub.io"):
        yield
