"""Airline engineered defects live in the airline domain module (roadmap P3-6).

The other four domains keep their defect catalog in a domain module; the
airline catalog used to live in ``app.core.defects``. It now lives in
``app.domains.airline.defects`` and ``app.core.defects`` re-exports the same
objects, so every existing import keeps working.
"""

import importlib

from app.core import defects as core_defects


def test_airline_defects_module_owns_the_registry():
    airline = importlib.import_module("app.domains.airline.defects")
    assert set(airline.DEFECT_REGISTRY) == {
        "OVERBOOKING_RACE",
        "CALCULATION_DRIFT",
        "STALE_INVENTORY",
        "UPSTREAM_GATEWAY_TIMEOUT",
        "SCHEMA_CONTRACT_VIOLATION",
    }
    assert airline.DefectType.__module__ == "app.domains.airline.defects"
    assert airline.DefectDefinition.__module__ == "app.domains.airline.defects"
    assert airline.get_active_defect.__module__ == "app.domains.airline.defects"


def test_core_defects_reexports_the_same_objects():
    airline = importlib.import_module("app.domains.airline.defects")
    for name in ("DefectType", "DefectDefinition", "DEFECT_REGISTRY", "get_active_defect"):
        assert getattr(core_defects, name) is getattr(airline, name), name


def test_routers_use_the_airline_module():
    from app.routers import bookings, defects, flight_search, payments

    airline = importlib.import_module("app.domains.airline.defects")
    assert flight_search.get_active_defect is airline.get_active_defect
    assert bookings.get_active_defect is airline.get_active_defect
    assert payments.get_active_defect is airline.get_active_defect
    assert defects.DEFECT_REGISTRY is airline.DEFECT_REGISTRY
