"""Keep the test session's own heap out of an in-process latency measurement.

Root cause of the flaky flight-search p95 tests (W21 PF1, W22 PF1): the perf
tests run inside the full pytest session, whose heap holds about 600k objects
by then (collected test modules, fixtures, coverage data). CPython's cyclic
GC runs a full (generation 2) pass over that whole heap every so often. Measured
locally on Python 3.13 with coverage on, PostgreSQL as in CI (W22 PF1): 20 full
passes in the first 36% of the suite (one every ~17 s), 86-411 ms each, median
about 313 ms. The pass holds the GIL, so when one lands inside a measured window
it adds its whole length to every request in flight. That is the signature of
the CI failures (run 49799475246: concurrent p95 429 ms with p50 60 ms;
sequential p95 265 ms with p50 10 ms). Injecting one full pass at a random
point of the window failed the old concurrent test in 30 of 30 runs (pass
162-319 ms); with the pre-existing heap frozen the same pass took 0-26 ms and
0 of 30 runs failed.

``frozen_session_heap`` collects once, then moves every object that exists at
that point into the permanent generation (``gc.freeze``), so the collector no
longer rescans it. The collector stays on: objects the measured requests
allocate are still tracked and collected inside the window, so that cost is
still part of the measured latency. Nothing is made faster except not
rescanning the test runner's own unrelated objects.

Reference: CPython 3.13 ``gc.freeze.__doc__``: "Freeze all current tracked
objects and ignore them for future collections."; ``gc.unfreeze.__doc__``:
"Put all objects in the permanent generation back into oldest generation."
(read 2026-12-16; documented at https://docs.python.org/3.13/library/gc.html).
"""

from __future__ import annotations

import gc
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def frozen_session_heap() -> Iterator[None]:
    """Freeze the objects that exist now for the duration of the block.

    On exit the objects are unfrozen again, unless the heap was already frozen
    when the block started (then the caller that froze it keeps that state).
    """
    already_frozen = gc.get_freeze_count() > 0
    gc.collect()
    gc.freeze()
    try:
        yield
    finally:
        if not already_frozen:
            gc.unfreeze()
