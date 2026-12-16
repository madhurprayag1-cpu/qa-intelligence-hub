"""Guards for gc_isolation.frozen_session_heap (W22 PF1).

The flight-search p95 tests rely on it to keep the test session's own heap
out of their timing. These checks are deterministic (no timing): they prove
what the helper freezes, that the garbage collector still collects what the
measured code allocates, and that the heap is restored afterwards.
"""

import gc
import weakref

from gc_isolation import frozen_session_heap


class _Node:
    """A plain object that can sit in a reference cycle and be weak-referenced."""

    def __init__(self) -> None:
        self.other: object = None


def _tracked(obj: object) -> bool:
    """True when ``obj`` is in one of the collector's generations (not frozen)."""
    return any(o is obj for o in gc.get_objects())


def test_objects_from_before_the_window_are_frozen_and_unfrozen_after():
    assert gc.get_freeze_count() == 0, "precondition: nothing else froze the heap"
    before = [object()]  # a list is tracked by the collector

    with frozen_session_heap():
        assert gc.get_freeze_count() > 0
        assert not _tracked(before), "pre-existing objects must not be rescanned in the window"
        inside = [object()]
        assert _tracked(inside), "objects created in the window must stay tracked"

    assert gc.get_freeze_count() == 0
    assert _tracked(before)


def test_garbage_made_inside_the_window_is_still_collected():
    """The collector stays on: a request's own cyclic garbage costs as usual."""
    with frozen_session_heap():
        a, b = _Node(), _Node()
        a.other, b.other = b, a  # a reference cycle: only the cyclic GC frees it
        probe = weakref.ref(a)
        del a, b
        gc.collect()
        assert probe() is None


def test_an_outer_freeze_is_left_as_it_was():
    gc.freeze()
    try:
        outer_count = gc.get_freeze_count()
        with frozen_session_heap():
            pass
        assert gc.get_freeze_count() >= outer_count
    finally:
        gc.unfreeze()
    assert gc.get_freeze_count() == 0
