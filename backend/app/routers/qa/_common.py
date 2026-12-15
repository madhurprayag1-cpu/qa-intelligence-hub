"""Shared setup for the QA platform router modules: engine paths, auth and input caps."""

import logging
import sys
from pathlib import Path
from typing import Annotated, Optional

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
