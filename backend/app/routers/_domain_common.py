"""Scaffolding shared by the synthetic domain routers (gap review S23).

The FinTech, Healthcare, Telecom and E-commerce routers each keep hermetic
module-level stores (dicts, lists, sets), one lock that serialises the
handlers mutating them, a reset hook that empties them, and a GET /defects
catalogue built from the domain's defect registry. This module holds that
common code once. It changes no route, status code or response body.

The stores themselves stay module globals of each router (tests and other
modules reach them by name); these helpers only act on the objects passed in.
"""

import threading
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Protocol, Type, TypeVar

_DefectT = TypeVar("_DefectT", bound=Enum)


class _Clearable(Protocol):
    def clear(self) -> None: ...


def store_lock() -> threading.Lock:
    """The lock of one domain's in-memory stores.

    Pass it to ``app.core.concurrency.serialized`` on every handler that
    mutates those stores, so ID generation and balance updates stay one at a time.
    """
    return threading.Lock()


def clear_stores(*stores: _Clearable) -> None:
    """Empty each store in place (the objects stay the same, so references held elsewhere stay valid)."""
    for store in stores:
        store.clear()


def defect_catalog(registry: Mapping[str, Any], *, include_code: bool = True) -> List[Dict[str, Any]]:
    """The GET /<domain>/defects body: one entry per registry defect, in registry order.

    ``id`` is the definition's own ``id`` where it has one, else its registry key
    (the E-commerce definitions carry no ``id``). ``include_code`` drops the
    ``code`` key for catalogues that never exposed it (Healthcare). Key order
    matches what the routers returned before this helper existed.
    """
    catalog: List[Dict[str, Any]] = []
    for key, definition in registry.items():
        entry: Dict[str, Any] = {"id": getattr(definition, "id", key)}
        if include_code:
            entry["code"] = definition.code
        entry.update(
            name=definition.name,
            category=definition.category,
            affected_endpoint=definition.affected_endpoint,
            description=definition.description,
            how_to_reproduce=definition.how_to_reproduce,
            expected_qa_detection=definition.expected_qa_detection,
            headers=definition.headers,
        )
        catalog.append(entry)
    return catalog


def resolve_registry_defect(
    header: Optional[str], registry: Mapping[str, Any], kind: Type[_DefectT]
) -> Optional[_DefectT]:
    """The registry defect an X-Simulate-Defect header names: a registry key, else an entry's ``code``, else None."""
    if not header:
        return None
    value = header.strip()
    if value in registry:
        return kind(value)
    return next((kind(key) for key, definition in registry.items() if definition.code == value), None)
