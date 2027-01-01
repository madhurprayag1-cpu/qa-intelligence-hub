"""Capability catalog routes: /qa/catalog, /qa/catalog/summary, /qa/capabilities.

The capability catalog is built ahead of time (qa-engine/catalog_manager.py)
and shipped with the app. Requests only read it: they never run pytest or
write catalog files (roadmap P2-12).
"""

import json
import threading
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException

from app.core.evidence_explorer import get_capability_by_id, get_detailed_test_evidence
from app.routers.qa._common import _REPO_ROOT, PageSize, SearchQuery, ShortQuery, filter_eq, logger, paginate
from app.schemas.common import ErrorDetail
from app.schemas.qa import QaCapabilityDetail, QaCatalogPage, QaCatalogSummary
from domain_registry import domain_registry

router = APIRouter()

_MASTER_CATALOG_PATH = _REPO_ROOT / "tests" / "catalog" / "master_catalog.json"
_CATALOG_UNAVAILABLE = (
    "Capability catalog unavailable: the prebuilt tests/catalog/master_catalog.json is not part of this deployment."
)
_catalog_lock = threading.Lock()
_catalog_cache: Optional[Tuple[float, Dict[str, Any]]] = None


def _load_master_catalog() -> Optional[Dict[str, Any]]:
    """Return the prebuilt master catalog, cached until the file changes; None if it is missing or unreadable."""
    global _catalog_cache
    try:
        mtime = _MASTER_CATALOG_PATH.stat().st_mtime
    except OSError:
        return None
    cached = _catalog_cache
    if cached is not None and cached[0] == mtime:
        return cached[1]
    with _catalog_lock:
        try:
            with open(_MASTER_CATALOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            logger.exception("Could not read capability catalog %s", _MASTER_CATALOG_PATH)
            return None
        if not isinstance(data, dict):
            logger.error("Capability catalog %s is not a JSON object", _MASTER_CATALOG_PATH)
            return None
        _catalog_cache = (mtime, data)
        return data


def _require_master_catalog() -> Dict[str, Any]:
    data = _load_master_catalog()
    if data is None:
        raise HTTPException(status_code=503, detail=_CATALOG_UNAVAILABLE)
    return data


_CATALOG_RESPONSES: dict[int | str, dict[str, Any]] = {503: {"description": _CATALOG_UNAVAILABLE, "model": ErrorDetail}}


@router.get("/catalog", response_model=QaCatalogPage, responses=_CATALOG_RESPONSES)
def get_capability_catalog(
    domain: ShortQuery = None,
    layer: ShortQuery = None,
    priority: ShortQuery = None,
    search: SearchQuery = None,
    page: int = 1,
    limit: PageSize = 50,
):
    """Returns paginated, searchable capability catalog across all domains and test layers.

    Reads the prebuilt catalog only; answers 503 when it is not deployed.
    """
    caps = _require_master_catalog().get("capabilities", [])

    filtered = filter_eq(caps, "domain", domain)
    filtered = filter_eq(filtered, "layer", layer)
    filtered = filter_eq(filtered, "priority", priority)
    if search:
        s = search.lower()
        filtered = [
            c
            for c in filtered
            if s in c.get("id", "").lower()
            or s in c.get("feature", "").lower()
            or s in c.get("description", "").lower()
            or s in c.get("source_test", "").lower()
        ]

    return paginate(filtered, page, limit, "capabilities")


@router.get(
    "/catalog/summary",
    response_model=QaCatalogSummary,
    response_model_exclude_unset=True,
    responses=_CATALOG_RESPONSES,
)
def get_catalog_summary():
    """Returns aggregated summary metrics of the Master Capability Inventory.

    Reads the prebuilt catalog only; answers 503 when it is not deployed.
    """
    data = _require_master_catalog()
    return {
        **data.get("summary", {}),
        "active_domain": domain_registry.get_active_domain_id(),
        "total_capabilities": data.get("summary", {}).get("total_capabilities", len(data.get("capabilities", []))),
    }


@router.get("/capabilities", response_model=QaCatalogPage, responses=_CATALOG_RESPONSES)
def list_capabilities(
    domain: ShortQuery = None,
    layer: ShortQuery = None,
    priority: ShortQuery = None,
    search: SearchQuery = None,
    page: int = 1,
    limit: PageSize = 50,
):
    """Alias for /qa/catalog to provide canonical capability resource."""
    return get_capability_catalog(domain=domain, layer=layer, priority=priority, search=search, page=page, limit=limit)


@router.get(
    "/capabilities/{capability_id}",
    response_model=QaCapabilityDetail,
    response_model_exclude_unset=True,
    responses={404: {"model": ErrorDetail}},
)
def get_capability_details(capability_id: str):
    """Returns single capability details and its execution status."""
    cap = get_capability_by_id(capability_id)
    if not cap:
        raise HTTPException(status_code=404, detail=f"Capability '{capability_id}' not found")
    evidence = get_detailed_test_evidence(capability_id)
    return {
        **cap,
        "capability_id": cap.get("id", capability_id),
        "name": cap.get("feature", capability_id),
        "status": cap.get("current_status", "VERIFIED"),
        "capability": cap,
        "latest_execution": evidence,
    }
