"""Serialisation for routes that mutate the in-memory domain stores.

Database-backed routes are plain ``def`` so FastAPI runs them in its threadpool
instead of blocking the event loop (see tests/unit/test_route_event_loop_safety.py).
The synthetic domains also keep module-level dict/list stores and derive IDs
from their size (``len(store) + 1``). On the event loop those handlers could
never interleave; in the threadpool they can, which would hand two requests
the same ID or lose a balance update.

``serialized(lock)`` restores the one-at-a-time guarantee for exactly those
mutating handlers, while waiting happens in worker threads, never on the loop.
Intentional defects (e.g. DOUBLE_DEBIT_RACE) are simulated explicitly via the
X-Simulate-Defect header and do not rely on real interleaving.
"""

import functools
import threading
from typing import Callable, TypeVar

F = TypeVar("F", bound=Callable)


def serialized(lock: threading.Lock) -> Callable[[F], F]:
    def decorator(func: F) -> F:
        @functools.wraps(func)  # keeps the signature FastAPI uses for injection
        def wrapper(*args, **kwargs):
            with lock:
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator
