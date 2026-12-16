"""Shared domain-router scaffolding (gap review S23).

The FinTech, Healthcare, Telecom and E-commerce routers now take their store
lock, store reset and defect catalogue from app.routers._domain_common. These
tests pin that the extraction changed nothing a client or a test sees: the
catalogues are equal, key for key and in order, to the inline lists the
routers built before, and resets still empty the same store objects.
"""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from app.core.concurrency import serialized
from app.routers import _domain_common, ecommerce, fintech, healthcare, telecom
from app.routers._domain_common import clear_stores, defect_catalog, store_lock
from domains.ecommerce.defects import ECOMMERCE_DEFECT_REGISTRY
from domains.fintech.defects import FINTECH_DEFECT_REGISTRY
from domains.healthcare.defects import HEALTHCARE_DEFECT_REGISTRY

CATALOG_FIELDS = (
    "name",
    "category",
    "affected_endpoint",
    "description",
    "how_to_reproduce",
    "expected_qa_detection",
    "headers",
)


def _legacy_catalog(registry, *, id_from_key, include_code):
    """The list comprehension each router used before the extraction."""
    out = []
    for key, d in registry.items():
        entry = {"id": key if id_from_key else d.id}
        if include_code:
            entry["code"] = d.code
        entry.update({name: getattr(d, name) for name in CATALOG_FIELDS})
        out.append(entry)
    return out


@pytest.mark.parametrize(
    "handler,registry,id_from_key,include_code",
    [
        (fintech.list_fintech_defects, FINTECH_DEFECT_REGISTRY, False, True),
        (healthcare.list_healthcare_defects, HEALTHCARE_DEFECT_REGISTRY, False, False),
        (ecommerce.list_ecommerce_defects, ECOMMERCE_DEFECT_REGISTRY, True, True),
    ],
)
def test_defect_catalogues_equal_the_old_inline_lists(handler, registry, id_from_key, include_code):
    got = asyncio.run(handler())
    want = _legacy_catalog(registry, id_from_key=id_from_key, include_code=include_code)
    assert got == want
    assert [list(entry) for entry in got] == [list(entry) for entry in want]  # same key order
    assert len(got) == len(registry) > 0


def test_defect_catalog_prefers_definition_id_and_can_drop_code():
    fields = dict.fromkeys(CATALOG_FIELDS[:-1], "x")
    with_id = SimpleNamespace(id="OWN-ID", code="DEF-X-001", headers={"X-Simulate-Defect": "DEF-X-001"}, **fields)
    without_id = SimpleNamespace(code="DEF-X-001", headers={}, **fields)
    assert defect_catalog({"KEY": with_id})[0]["id"] == "OWN-ID"
    assert defect_catalog({"KEY": without_id})[0]["id"] == "KEY"
    assert "code" not in defect_catalog({"KEY": with_id}, include_code=False)[0]
    assert defect_catalog({}) == []


def test_clear_stores_empties_in_place():
    d, lst, st = {"a": 1}, [1, 2], {3}
    ids = (id(d), id(lst), id(st))
    clear_stores(d, lst, st)
    assert (d, lst, st) == ({}, [], set())
    assert (id(d), id(lst), id(st)) == ids


def test_store_lock_is_a_fresh_lock_per_domain():
    locks = [store_lock(), store_lock()]
    assert all(isinstance(lock, type(threading.Lock())) for lock in locks)
    assert locks[0] is not locks[1]
    for router in (ecommerce, healthcare, telecom):
        assert isinstance(router._STORE_LOCK, type(threading.Lock()))
    assert len({id(ecommerce._STORE_LOCK), id(healthcare._STORE_LOCK), id(telecom._STORE_LOCK)}) == 3

    calls = []

    @serialized(locks[0])
    def mutate():
        calls.append(locks[0].locked())

    mutate()
    assert calls == [True] and not locks[0].locked()


def test_router_resets_clear_the_same_module_stores():
    telecom._PROCESSED_CDR_KEYS.add("probe")
    telecom._CDR_STORE["probe"] = object()
    subscribers = telecom._SUBSCRIBER_STORE
    telecom.reset_telecom_store()
    assert telecom._SUBSCRIBER_STORE is subscribers
    assert not telecom._PROCESSED_CDR_KEYS and not telecom._CDR_STORE

    healthcare._OBSERVATION_STORE.append({"id": "probe"})
    healthcare._PATIENT_STORE["probe"] = {}
    healthcare.reset_healthcare_store()
    assert healthcare._OBSERVATION_STORE == [] and healthcare._PATIENT_STORE == {}

    try:
        ecommerce._REFUND_STORE["probe"] = {}
        ecommerce._PRODUCT_STORE.clear()
        ecommerce.reset_ecommerce_store()
        assert "probe" not in ecommerce._REFUND_STORE
        assert ecommerce._PRODUCT_STORE and ecommerce._PROMO_STORE  # re-seeded after the clear
    finally:
        ecommerce.reset_ecommerce_store()


def test_scaffolding_lives_in_one_module():
    """No domain router builds its own lock or its own defect list any more."""
    import inspect

    for router in (ecommerce, fintech, healthcare, telecom):
        source = inspect.getsource(router)
        assert "threading.Lock()" not in source, router.__name__
        assert '"expected_qa_detection": d.expected_qa_detection' not in source, router.__name__
    assert _domain_common.__name__ == "app.routers._domain_common"
