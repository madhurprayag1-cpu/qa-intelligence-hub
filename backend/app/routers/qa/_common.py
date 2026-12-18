"""Shared setup for the QA platform router modules: engine paths, auth, input caps and list paging."""

import logging
import sys
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional

from fastapi import Depends, Query
from pydantic import Field

from app.core.auth import get_current_user, require_roles

# backend/app/routers/qa/_common.py -> repository root
_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))
if str(_REPO_ROOT / "ai-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "ai-engine"))

logger = logging.getLogger("qahub.qa")

# Roadmap P1-6: every write and every sensitive read has its own auth
# dependency, so a deploy without the production edge middleware (Docker,
# Render) is not open. Admin always passes require_roles.
AUTHENTICATED = Depends(get_current_user)
QA_STAFF = Depends(require_roles(["qa_engineer"]))
INCIDENT_RESPONDERS = Depends(require_roles(["qa_engineer", "release_manager"]))

# Input caps (roadmap P2-9). Far above real use; oversized input gets 422.
MAX_LIST_ITEMS = 200
MAX_PAGE_SIZE = 200
ShortText = Annotated[str, Field(max_length=100)]
PathText = Annotated[str, Field(max_length=500)]
LongText = Annotated[str, Field(max_length=5000)]
ShortQuery = Annotated[Optional[str], Query(max_length=100)]
SearchQuery = Annotated[Optional[str], Query(max_length=200)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]


def filter_eq(rows: List[Dict[str, Any]], key: str, value: Optional[str]) -> List[Dict[str, Any]]:
    """Rows whose ``key`` equals ``value`` (case-insensitive); all rows when ``value`` is empty or "all"."""
    if not value or value.lower() == "all":
        return rows
    return [r for r in rows if r.get(key, "").lower() == value.lower()]


def paginate(items: List[Any], page: int, limit: int, key: str) -> Dict[str, Any]:
    """One page of ``items`` under ``key`` with total, page (below 1 reads as 1), limit and total_pages."""
    total = len(items)
    page = max(1, page)
    start = (page - 1) * limit
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit if total > 0 else 1,
        key: items[start : start + limit],
    }
