import json
import logging
import secrets
import sys
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import DataError, SQLAlchemyError
from sqlalchemy.orm import Session
from app.core.timeutil import isoformat_utc, utc_now
from app.core.auth import User, require_roles
from app.core.errors import unprocessable
from app.db.database import get_db
from app.models.quality_gate_run import QualityGateRunModel
from app.schemas.common import ErrorDetail
from app.schemas.quality_gate import (  # noqa: F401  (also importable from this router)
    QualityGateOverrideResponse,
    QualityGateResponse,
    QualityPolicySchema,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))

from quality_gate import (
    PRESET_POLICIES,
    QualityGateInput,
    QualityGatePolicy,
    evaluate_policy_gate,
)

router = APIRouter(prefix="/quality-gate", tags=["quality-gate"])
logger = logging.getLogger("qahub.quality_gate")

# Input caps (roadmap P2-9). Far above real use; oversized input gets 422.
MAX_RUNS_PAGE = 200
ShortText = Annotated[str, Field(max_length=100)]
# Free-form metadata is stored with the audit record: cap keys and serialised size.
# Checked by a validator, not Field(max_length=...), so the OpenAPI contract is unchanged.
MAX_METADATA_KEYS = 50
MAX_METADATA_CHARS = 20_000
# The counts are stored in 4-byte INTEGER columns. Checked in the handler, not
# with Field(le=...), so the OpenAPI contract is unchanged.
MAX_STORED_COUNT = 2_147_483_647
HISTORY_UNAVAILABLE = "Quality gate history is temporarily unavailable"
_HISTORY_RESPONSES: dict[int | str, dict[str, Any]] = {503: {"description": HISTORY_UNAVAILABLE, "model": ErrorDetail}}


def _history_unavailable(request: Request, action: str) -> HTTPException:
    """Log a quality-gate history DB failure with the request ID and build the 503 (roadmap P1-1)."""
    request_id = getattr(request.state, "request_id", None)
    logger.exception("Quality gate history %s failed (request_id=%s)", action, request_id)
    return HTTPException(status_code=503, detail=HISTORY_UNAVAILABLE)


class EvaluateQualityGateRequest(BaseModel):
    policy_name: Optional[ShortText] = "PRODUCTION_STRICT"
    custom_policy: Optional[QualityPolicySchema] = None
    total_tests: int = Field(default=0, ge=0)
    passed_tests: int = Field(default=0, ge=0)
    failed_tests: int = Field(default=0, ge=0)
    skipped_tests: int = Field(default=0, ge=0)
    critical_defects: int = Field(default=0, ge=0)
    contract_failures: int = Field(default=0, ge=0)
    security_vulnerabilities: int = Field(default=0, ge=0)
    critical_security_vulnerabilities: int = Field(default=0, ge=0)
    pci_dss_violations: int = Field(default=0, ge=0)
    security_compliance_rate: Optional[float] = None
    security_findings: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=1000)
    rag_groundedness_score: Optional[float] = None
    rag_context_relevance_score: Optional[float] = None
    rag_citation_accuracy_score: Optional[float] = None
    rag_truthful_refusal_score: Optional[float] = None
    flaky_tests: int = Field(default=0, ge=0)
    metadata: Optional[Dict[str, Any]] = None

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if value is None:
            return value
        if len(value) > MAX_METADATA_KEYS:
            raise ValueError(f"metadata must have at most {MAX_METADATA_KEYS} keys")
        if len(json.dumps(value, default=str)) > MAX_METADATA_CHARS:
            raise ValueError(f"metadata must be at most {MAX_METADATA_CHARS} characters when serialised")
        return value


def _policy_schema(policy: QualityGatePolicy) -> QualityPolicySchema:
    """API view of a policy, read from the qa-engine dataclass the CLI gate uses."""
    return QualityPolicySchema(**{name: getattr(policy, name) for name in QualityPolicySchema.model_fields})


def _gate_input(payload: EvaluateQualityGateRequest) -> QualityGateInput:
    """Same QualityGateInput the CLI gate builds; fields the API does not take keep the dataclass defaults."""
    signals = payload.model_dump(exclude={"policy_name", "custom_policy"})
    signals["security_findings"] = signals["security_findings"] or []
    signals["metadata"] = signals["metadata"] or {}
    return QualityGateInput(**signals)


def _require_storable_counts(payload: EvaluateQualityGateRequest) -> None:
    for name in EvaluateQualityGateRequest.model_fields:
        value = getattr(payload, name)
        if isinstance(value, int) and value > MAX_STORED_COUNT:
            raise unprocessable(
                f"Input should be less than or equal to {MAX_STORED_COUNT}", ("body", name), "less_than_equal"
            )


@router.get("/policies", response_model=Dict[str, QualityPolicySchema])
async def get_policies():
    """Retrieve all standard preset Quality Gate policies."""
    return {key: _policy_schema(p) for key, p in PRESET_POLICIES.items()}


@router.post(
    "/evaluate",
    response_model=QualityGateResponse,
    responses={400: {"model": ErrorDetail}, **_HISTORY_RESPONSES},
    # Persists a gate audit record (roadmap P1-6): QA and release staff. Admin always passes.
    dependencies=[Depends(require_roles(["qa_engineer", "release_manager"]))],
)
def evaluate_gate_endpoint(
    payload: EvaluateQualityGateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Evaluate release quality gate against specified policy and test execution signals.
    Persists evaluation audit trail into PostgreSQL for historical trend tracking.
    Answers 503 when the audit record cannot be saved, so no run ID is returned for an unsaved run.
    """
    _require_storable_counts(payload)
    policy: QualityGatePolicy
    if payload.custom_policy:
        policy = QualityGatePolicy(**payload.custom_policy.model_dump())
    elif payload.policy_name in PRESET_POLICIES:
        policy = PRESET_POLICIES[payload.policy_name]
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown policy '{payload.policy_name}'. Available: {list(PRESET_POLICIES.keys())}",
        )

    gate_input = _gate_input(payload)
    res = evaluate_policy_gate(gate_input, policy)
    run_id = f"QG-RUN-{secrets.token_hex(4).upper()}"

    # Persist audit log to database if session is active
    if db is not None:
        try:
            record = QualityGateRunModel(
                run_id=run_id,
                policy_name=res.policy_name,
                passed=res.passed,
                status=res.status,
                pass_rate=res.pass_rate,
                failure_rate=res.failure_rate,
                total_tests=res.total,
                passed_tests=res.passed_tests,
                failed_tests=res.failed_tests,
                skipped_tests=res.skipped,
                critical_defects=payload.critical_defects,
                contract_failures=payload.contract_failures,
                security_vulnerabilities=payload.security_vulnerabilities,
                rag_groundedness_score=payload.rag_groundedness_score,
                violations=res.violations,
                signals=res.signals,
            )
            db.add(record)
            db.commit()
        except DataError:
            # A value the database refuses is a bad request (422, app.core.errors), not an outage.
            db.rollback()
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            raise _history_unavailable(request, "write") from exc

    return QualityGateResponse(
        run_id=run_id,
        passed=res.passed,
        status=res.status,
        policy_name=res.policy_name,
        pass_rate=res.pass_rate,
        failure_rate=res.failure_rate,
        total=res.total,
        passed_tests=res.passed_tests,
        failed_tests=res.failed_tests,
        skipped=res.skipped,
        violations=res.violations,
        signals=res.signals,
        evaluated_at=res.evaluated_at,
    )


@router.get("/runs", response_model=List[QualityGateResponse], responses=_HISTORY_RESPONSES)
def list_quality_gate_runs(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=MAX_RUNS_PAGE)] = 20,
    policy: Annotated[Optional[str], Query(max_length=100)] = None,
    db: Session = Depends(get_db),
):
    """Retrieve historical quality gate execution runs and audit telemetry."""
    query = select(QualityGateRunModel).order_by(QualityGateRunModel.created_at.desc()).limit(limit)
    if policy:
        query = query.where(QualityGateRunModel.policy_name == policy)
    try:
        runs = db.execute(query).scalars().all()
    except DataError:
        raise  # a value the database refuses, such as a NUL character: 422, not an outage
    except SQLAlchemyError as exc:
        raise _history_unavailable(request, "read") from exc
    return [
        QualityGateResponse(
            run_id=r.run_id,
            passed=r.passed,
            status=r.status,
            policy_name=r.policy_name,
            pass_rate=r.pass_rate,
            failure_rate=r.failure_rate,
            total=r.total_tests,
            passed_tests=r.passed_tests,
            failed_tests=r.failed_tests,
            skipped=r.skipped_tests,
            violations=r.violations or [],
            signals=r.signals or {},
            evaluated_at=isoformat_utc(r.created_at),
        )
        for r in runs
    ]


@router.get(
    "/runs/{run_id}",
    response_model=QualityGateResponse,
    responses={404: {"model": ErrorDetail}, **_HISTORY_RESPONSES},
)
def get_quality_gate_run(
    run_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Fetch audit telemetry for a specific historical quality gate execution."""
    try:
        record = db.execute(
            select(QualityGateRunModel).where(QualityGateRunModel.run_id == run_id)
        ).scalar_one_or_none()
    except DataError:
        raise  # a value the database refuses, such as a NUL character: 422, not an outage
    except SQLAlchemyError as exc:
        raise _history_unavailable(request, "read") from exc

    if not record:
        raise HTTPException(status_code=404, detail=f"Quality gate run '{run_id}' not found")

    return QualityGateResponse(
        run_id=record.run_id,
        passed=record.passed,
        status=record.status,
        policy_name=record.policy_name,
        pass_rate=record.pass_rate,
        failure_rate=record.failure_rate,
        total=record.total_tests,
        passed_tests=record.passed_tests,
        failed_tests=record.failed_tests,
        skipped=record.skipped_tests,
        violations=record.violations or [],
        signals=record.signals or {},
        evaluated_at=isoformat_utc(record.created_at),
    )


class OverrideQualityGateRequest(BaseModel):
    override_reason: str = Field(min_length=5, max_length=255)
    target_release: ShortText = "v1.0.0"
    approver_notes: Optional[str] = Field(default=None, max_length=2000)


@router.post("/override", response_model=QualityGateOverrideResponse)
async def override_quality_gate(
    payload: OverrideQualityGateRequest,
    current_user: User = Depends(require_roles(["release_manager", "admin"])),
):
    """Allows authorized Release Managers or Admins to sign off an emergency quality gate override."""
    return QualityGateOverrideResponse(
        approved=True,
        override_by=current_user.email,
        override_role=current_user.role,
        target_release=payload.target_release,
        reason=payload.override_reason,
        audit_timestamp=isoformat_utc(utc_now()),
    )
