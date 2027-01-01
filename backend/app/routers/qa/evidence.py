"""Execution evidence explorer routes: /qa/evidence/latest, /qa/tests, /qa/runs."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.core.evidence_explorer import (
    _load_evidence_file,
    get_all_runs,
    get_detailed_test_evidence,
    get_paginated_tests,
    get_run_detail,
)
from app.core.test_history import get_test_history
from app.routers.qa import _common
from app.routers.qa._common import PageSize, SearchQuery, ShortQuery, filter_eq, paginate
from app.schemas.common import ErrorDetail
from app.schemas.qa import QaLatestEvidence, QaRunPage, QaRunSummary, QaTestEvidence, QaTestHistory, QaTestPage

router = APIRouter()

# Also answered by the two list routes: a page of an unknown run is never another run's page.
_RUN_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorDetail, "description": "No stored run has this run_id."}
}


def _tests_page(run_id: str | None, **filters: Any) -> dict[str, Any]:
    """One page of a run's tests; 404 when ``run_id`` names no stored run."""
    page = get_paginated_tests(run_id=run_id, **filters)
    if page is None:
        raise HTTPException(status_code=404, detail=f"Execution run '{run_id}' not found")
    return page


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
            "pass_rate": 0,
            "records": [],
            "message": "No evidence record file found. CI writes it.",
        }

    data = _load_evidence_file(ev_path)
    if not data:
        raise HTTPException(status_code=500, detail="Evidence snapshot could not be loaded")

    records = filter_eq(data.get("records", []), "domain", domain)
    records = filter_eq(records, "status", status)
    records = filter_eq(records, "layer", layer)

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


@router.get("/tests", response_model=QaTestPage, responses=_RUN_NOT_FOUND)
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
    return _tests_page(
        run_id,
        domain=domain,
        layer=layer,
        status=status,
        search=search,
        page=page,
        limit=limit,
    )


@router.get("/test-history", response_model=QaTestHistory)
def test_history(
    test_id: Annotated[str, Query(min_length=1, max_length=2048)],
    limit: Annotated[int, Query(ge=10, le=50)] = 10,
):
    """Retained observations for the exact stable test identifier."""
    if limit not in (10, 20, 30, 50):
        raise HTTPException(status_code=422, detail="History limit must be 10, 20, 30 or 50")
    return get_test_history(test_id, limit)


@router.get(
    "/tests/{test_id:path}",
    response_model=QaTestEvidence,
    response_model_exclude_unset=True,
    responses={404: {"model": ErrorDetail}},
)
def get_test_details(test_id: str, run_id: ShortQuery = None):
    """Returns the stored evidence of one test in the chosen run (the latest run when none is named)."""
    details = get_detailed_test_evidence(test_id, run_id=run_id)
    if not details:
        in_run = f" in run '{run_id}'" if run_id else ""
        raise HTTPException(status_code=404, detail=f"Evidence for test '{test_id}' not found{in_run}")
    return details


@router.get("/runs", response_model=QaRunPage)
def list_runs(page: int = 1, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    """Returns all discovered execution runs with metadata and pass rates."""
    return paginate(get_all_runs(), page, limit, "runs")


@router.get("/runs/{run_id}", response_model=QaRunSummary, responses={404: {"model": ErrorDetail}})
def get_run_details(run_id: str):
    """Returns complete summary and domain/layer breakdown for a specific execution run."""
    run_info = get_run_detail(run_id)
    if not run_info:
        raise HTTPException(status_code=404, detail=f"Execution run '{run_id}' not found")
    return run_info


@router.get("/runs/{run_id}/tests", response_model=QaTestPage, responses=_RUN_NOT_FOUND)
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
    return _tests_page(
        run_id,
        domain=domain,
        layer=layer,
        status=status,
        search=search,
        page=page,
        limit=limit,
    )
