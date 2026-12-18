"""Fixtures shared by the migration tests in this folder (none of them is autouse)."""

import pytest

from tests.helpers.migrations import migration_config


@pytest.fixture()
def alembic_config():
    """Config without an ini file, so env.py does not reconfigure pytest logging."""
    return migration_config()
