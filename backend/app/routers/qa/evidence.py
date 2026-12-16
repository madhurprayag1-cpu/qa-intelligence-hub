"""Execution evidence explorer routes: /qa/evidence/latest, /qa/tests, /qa/runs."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.core.evidence_explorer import (
    _load_evidence_file,
    get_all_runs,
    get_detailed_test_evidence,
    get_paginated_tests,
    get_run_detail,
)
from app.routers.qa import _common
from app.routers.qa._common import PageSize, SearchQuery, ShortQuery
from app.schemas.common import ErrorDetail
from app.schemas.qa import QaLatestEvidence, QaRunPage, QaRunSummary, QaTestEvidence, QaTestPage

router = APIRouter()


@router.get("/evidence/latest", response_model=QaLatestEvidence, response_model_exclude_unset=True)
def get_latest_evidence(
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    domain: ShortQuery = None,
    status: ShortQuery = None,
    layer: ShortQuery = None,
):
    """Returns the most recent structured test execution run and evidence records."""
    ev_path = _common._REPO_ROOT / ".qa" / "evidence" / "latest_evidence.json"
    if not ev_path.exists():
        return {
            "run_id": "NONE",
            "total_tests": 0,
            "passed_tests": 0,
            "failed_tests": 0,
            "pass_rate": 100.0,
            "records": [],
            "message": "No evidence record file found. Run orchestrator to collect evidence.",
        }

    data = _load_evidence_file(ev_path)
    if not data:
        raise HTTPException(status_code=500, detail="Evidence snapshot could not be loaded")

    records = data.get("records", [])
    if domain and domain.lower() != "all":
        records = [r for r in records if r.get("domain", "").lower() == domain.lower()]
    if status and status.lower() != "all":
        records = [r for r in records if r.get("status", "").lower() == status.lower()]
    if layer and layer.lower() != "all":
        records = [r for r in records if r.get("layer", "").lower() == layer.lower()]

    return {
        "run_id": data.get("run_id"),
        "total_tests": data.get("total_tests"),
        "passed_tests": data.get("passed_tests"),
        "failed_tests": data.get("failed_tests"),
        "skipped_tests": data.get("skipped_tests", 0),
        "pass_rate": data.get("pass_rate"),
        "total_duration_sec": data.get("total_duration_sec"),
        "timestamp": data.get("timestamp"),
        "environment": data.get("environment"),
        "commit_sha": data.get("commit_sha"),
        "filtered_count": len(records),
        "records": records[:limit],
    }


@router.get("/tests", response_model=QaTestPage)
def list_tests(
    run_id: ShortQuery = None,
    domain: ShortQuery = None,
    layer: ShortQuery = None,
    status: ShortQuery = "ALL",
    search: SearchQuery = None,
    page: int = 1,
    limit: PageSize = 50,
):
    """Returns paginated automated tests from execution evidence with filter support."""
    return get_paginated_tests(
        run_id=run_id,
        domain=domain,
        layer=layer,
        status=status,
        search=search,
        page=page,
        limit=limit,
    )


@router.get("/tests/{test_id:path}", response_model=QaTestEvidence, responses={404: {"model": ErrorDetail}})
def get_test_details(test_id: str, run_id: ShortQuery = None):
    """Returns granular test evidence including Expected vs Actual assertions."""
    details = get_detailed_test_evidence(test_id, run_id=run_id)
    if not details:
        raise HTTPException(status_code=404, detail=f"Evidence for test '{test_id}' not found")
    return details


@router.get("/runs", response_model=QaRunPage)
def list_runs(page: int = 1, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    """Returns all discovered execution runs with metadata and pass rates."""
    all_runs = get_all_runs()
    total = len(all_runs)
    page = max(1, page)
    start_idx = (page - 1) * limit
    paginated = all_runs[start_idx : start_idx + limit]
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit if total > 0 else 1,
        "runs": paginated,
    }


@router.get("/runs/{run_id}", response_model=QaRunSummary, responses={404: {"model": ErrorDetail}})
def get_run_details(run_id: str):
    """Returns complete summary and domain/layer breakdown for a specific execution run."""
    run_info = get_run_detail(run_id)
    if not run_info:
        raise HTTPException(status_code=404, detail=f"Execution run '{run_id}' not found")
    return run_info


@router.get("/runs/{run_id}/tests", response_model=QaTestPage)
def get_run_tests(
    run_id: str,
    domain: ShortQuery = None,
    layer: ShortQuery = None,
    status: ShortQuery = "ALL",
    search: SearchQuery = None,
    page: int = 1,
    limit: PageSize = 50,
):
    """Returns tests executed within a specific run."""
    return get_paginated_tests(
        run_id=run_id,
        domain=domain,
        layer=layer,
        status=status,
        search=search,
        page=page,
        limit=limit,
    )
