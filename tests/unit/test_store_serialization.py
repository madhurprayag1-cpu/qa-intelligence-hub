"""app.core.concurrency.serialized keeps in-memory ID generation unique.

The synthetic domain routers derive IDs from ``len(store) + 1``. Since those
routes run in FastAPI's threadpool, concurrent requests could otherwise read
the same length and issue duplicate IDs.
"""

import inspect
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from app.core.concurrency import serialized


def _create(store, lock=None):
    def create(name: str, limit: int = 10) -> str:
        new_id = f"ID-{len(store) + 1:04d}"
        time.sleep(0.001)  # widen the read-then-write window
        store[new_id] = name
        return new_id

    return serialized(lock)(create) if lock else create


def test_serialized_handler_issues_unique_ids_under_concurrency():
    store: dict = {}
    create = _create(store, threading.Lock())
    with ThreadPoolExecutor(max_workers=16) as pool:
        ids = list(pool.map(lambda i: create(f"n{i}"), range(200)))
    assert len(set(ids)) == 200
    assert len(store) == 200


def test_serialized_preserves_signature_for_fastapi_injection():
    create = _create({}, threading.Lock())
    assert list(inspect.signature(create).parameters) == ["name", "limit"]
    assert not inspect.iscoroutinefunction(create)
