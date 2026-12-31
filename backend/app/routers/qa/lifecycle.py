"""Requirement traceability and production incident routes (/qa/requirements, /qa/production)."""

import json
import os
from dataclasses import asdict
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.errors import unprocessable
from app.core.timeutil import isoformat_utc, utc_now
from app.db.database import get_db
from app.models.lifecycle import ProductionIncidentModel, ProductionObservationModel, RequirementTraceModel
from app.routers.qa._common import (
    AUTHENTICATED,
    INCIDENT_RESPONDERS,
    MAX_LIST_ITEMS,
    QA_STAFF,
    PageSize,
    ShortQuery,
    ShortText,
)
from app.schemas.common import ErrorDetail
from app.schemas.qa import (
    QaDomainLockRequest,
    QaDomainSuggestion,
    QaDomainSuggestionRequest,
    QaEngineeringPlan,
    QaIncident,
    QaIncidentList,
    QaIncidentResolution,
    QaObservationRecorded,
    QaRequirementAnalysis,
    QaRequirementTestPlan,
    QaRequirementTrace,
    QaRoutingDecision,
)
from agents import RequirementAgent
from delivery.domain_router import lock_routing, suggest_domains

router = APIRouter()


@router.post(
    "/requirements/route/suggest",
    response_model=QaDomainSuggestion,
    dependencies=[AUTHENTICATED],
)
def suggest_requirement_route(req: QaDomainSuggestionRequest):
    """Compute a domain suggestion without persistence, provider calls or execution."""
    try:
        return asdict(suggest_domains(req.requirement))
    except ValueError as exc:
        raise unprocessable("Invalid routing requirement.", ("body", "requirement")) from exc


@router.post(
    "/requirements/route/lock",
    response_model=QaRoutingDecision,
    dependencies=[AUTHENTICATED],
)
def lock_requirement_route(req: QaDomainLockRequest):
    """Validate routing intent only; a receipt does not grant execution authority."""
    try:
        return asdict(
            lock_routing(
                req.requirement,
                req.suggestion_digest,
                primary_domain=req.primary_domain,
                secondary_domains=tuple(req.secondary_domains),
                override=req.override,
            )
        )
    except ValueError as exc:
        raise unprocessable("Routing selection is invalid or stale.") from exc


class RequirementAnalysisRequest(BaseModel):
    requirement: str = Field(..., min_length=5, max_length=5000, description="Business requirement to analyze")
    requirement_id: Optional[ShortText] = None
    domain: ShortText = "cross-domain"
    impacted_components: Optional[List[ShortText]] = Field(default=None, max_length=MAX_LIST_ITEMS)


@router.post("/requirements/analyze", response_model=QaRequirementAnalysis, dependencies=[QA_STAFF])
async def analyze_requirement(
    req: RequirementAnalysisRequest,
    db: Session = Depends(get_db),
):
    """Produce and persist requirement -> acceptance criteria -> test scenario traceability."""
    agent = RequirementAgent()
    run = await agent.execute(
        req.requirement,
        context={
            "requirement_id": req.requirement_id,
            "domain": req.domain,
            "impacted_components": req.impacted_components,
        },
    )
    if run.status != "COMPLETED" or not run.output:
        raise HTTPException(status_code=500, detail="Requirement analysis failed")
    try:
        result = json.loads(run.output)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"Requirement analysis produced invalid JSON: {exc}") from exc

    source_sha = os.getenv("VERCEL_GIT_COMMIT_SHA") or os.getenv("GITHUB_SHA")
    record = db.query(RequirementTraceModel).filter_by(requirement_id=result["requirement_id"]).first()
    if not record:
        record = RequirementTraceModel(
            requirement_id=result["requirement_id"],
            requirement=result["requirement"],
            domain=result.get("domain", "cross-domain"),
        )
        db.add(record)
    record.requirement = result["requirement"]
    record.domain = result.get("domain", "cross-domain")
    record.impacted_components = result.get("impacted_components", [])
    record.acceptance_criteria = result.get("acceptance_criteria", [])
    record.test_scenarios = result.get("test_scenarios", [])
    record.status = result.get("traceability_status", "READY_FOR_IMPLEMENTATION")
    record.source_sha = source_sha
    record.updated_at = utc_now()
    db.commit()

    return {
        **result,
        "run_id": run.run_id,
        "agent_id": run.agent_id,
        "source_sha": source_sha,
        "persisted": True,
        "events": [
            {
                "timestamp": e.timestamp,
                "event_type": e.event_type,
                "description": e.description,
            }
            for e in run.events
        ],
    }


class EngineeringPlanRequest(BaseModel):
    requirement_id: ShortText
    implementation_scope: Optional[List[ShortText]] = Field(default=None, max_length=MAX_LIST_ITEMS)


@router.get(
    "/requirements/{requirement_id}",
    response_model=QaRequirementTrace,
    responses={404: {"model": ErrorDetail}},
    dependencies=[AUTHENTICATED],
)
def get_requirement_trace(requirement_id: str, db: Session = Depends(get_db)):
    record = db.query(RequirementTraceModel).filter_by(requirement_id=requirement_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Requirement '{requirement_id}' not found")
    return {
        "requirement_id": record.requirement_id,
        "requirement": record.requirement,
        "domain": record.domain,
        "impacted_components": record.impacted_components or [],
        "acceptance_criteria": record.acceptance_criteria or [],
        "test_scenarios": record.test_scenarios or [],
        "engineering_plan": record.engineering_plan,
        "status": record.status,
        "source_sha": record.source_sha,
        "created_at": isoformat_utc(record.created_at) if record.created_at else None,
        "updated_at": isoformat_utc(record.updated_at) if record.updated_at else None,
    }


@router.post(
    "/requirements/{requirement_id}/engineering-plan",
    response_model=QaEngineeringPlan,
    responses={400: {"model": ErrorDetail}, 404: {"model": ErrorDetail}},
    dependencies=[QA_STAFF],
)
def create_engineering_plan(
    requirement_id: str,
    req: EngineeringPlanRequest,
    db: Session = Depends(get_db),
):
    if req.requirement_id != requirement_id:
        raise HTTPException(status_code=400, detail="Path and payload requirement IDs must match")
    record = db.query(RequirementTraceModel).filter_by(requirement_id=requirement_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Requirement '{requirement_id}' not found")

    components = (
        req.implementation_scope or record.impacted_components or ["API", "UI", "database", "security", "regression"]
    )
    normalized = [str(item) for item in components]
    phases = [
        {"step": 1, "name": "REQUIREMENT_REVIEW", "status": "READY"},
        {"step": 2, "name": "IMPACT_ANALYSIS", "status": "READY"},
        {"step": 3, "name": "BOUNDED_IMPLEMENTATION", "status": "HUMAN_REVIEW_REQUIRED"},
        {"step": 4, "name": "TEST_ENGINEERING", "status": "READY"},
        {"step": 5, "name": "SECURITY_VALIDATION", "status": "MANDATORY"},
        {"step": 6, "name": "FULL_REGRESSION", "status": "MANDATORY"},
        {"step": 7, "name": "PRODUCTION_STRICT_GATE", "status": "MANDATORY"},
        {"step": 8, "name": "RELEASE_AND_SERVING_REVISION_VERIFICATION", "status": "MANDATORY"},
    ]
    risk_flags = []
    lower = {x.lower() for x in normalized}
    if {"database", "migration", "schema"} & lower:
        risk_flags.append("DESTRUCTIVE_OR_SCHEMA_CHANGE_REQUIRES_HUMAN_APPROVAL")
    if "security" in lower:
        risk_flags.append("SECURITY_VALIDATION_REQUIRED")
    plan = {
        "requirement_id": requirement_id,
        "components": normalized,
        "phases": phases,
        "risk_flags": risk_flags,
        "human_approval_boundaries": [
            "production_credentials_or_permissions",
            "destructive_database_changes",
            "material_architecture_decisions",
            "ambiguous_business_rules",
            "unsafe_rollback_actions",
        ],
        "traceability_chain": {
            "requirement_id": requirement_id,
            "acceptance_criteria_count": len(record.acceptance_criteria or []),
            "test_scenario_count": len(record.test_scenarios or []),
            "implementation_sha": os.getenv("VERCEL_GIT_COMMIT_SHA") or os.getenv("GITHUB_SHA"),
        },
        "status": "PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION",
    }
    record.engineering_plan = plan
    record.status = "PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION"
    record.updated_at = utc_now()
    db.commit()
    return plan


@router.get(
    "/requirements/{requirement_id}/test-plan",
    response_model=QaRequirementTestPlan,
    responses={404: {"model": ErrorDetail}},
    dependencies=[AUTHENTICATED],
)
def get_requirement_test_plan(requirement_id: str, db: Session = Depends(get_db)):
    record = db.query(RequirementTraceModel).filter_by(requirement_id=requirement_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Requirement '{requirement_id}' not found")
    scenarios = record.test_scenarios or []
    layers = sorted({layer for scenario in scenarios for layer in scenario.get("required_layers", [])})
    return {
        "requirement_id": requirement_id,
        "total_scenarios": len(scenarios),
        "scenarios": scenarios,
        "required_layers": layers,
        "mandatory_gate": "PRODUCTION_STRICT",
        "pass_rule": "100% of applicable scenarios must pass; failures block release",
    }


class ProductionObservationRequest(BaseModel):
    source: str = Field(default="production", max_length=100)
    signal: str = Field(..., min_length=2, max_length=200)
    status: str = Field(..., min_length=2, max_length=50)
    summary: str = Field(..., min_length=5, max_length=5000)
    details: Dict[str, Any] = Field(default_factory=dict)
    serving_sha: Optional[ShortText] = None


@router.post("/production/observations", response_model=QaObservationRecorded, dependencies=[QA_STAFF])
async def record_production_observation(
    req: ProductionObservationRequest,
    db: Session = Depends(get_db),
):
    observation_id = f"OBS-{utc_now().strftime('%Y%m%d%H%M%S')}-{os.urandom(3).hex().upper()}"
    serving_sha = req.serving_sha or os.getenv("VERCEL_GIT_COMMIT_SHA")
    observation = ProductionObservationModel(
        observation_id=observation_id,
        source=req.source,
        signal=req.signal,
        status=req.status.upper(),
        summary=req.summary,
        details=req.details,
        serving_sha=serving_sha,
    )
    db.add(observation)

    incident = None
    status_upper = req.status.upper()
    if status_upper in {"ERROR", "CRITICAL"}:
        from agents import DefectRCAAgent

        agent = DefectRCAAgent()
        run = await agent.execute(
            f"Diagnose production observation: {req.summary}",
            context={
                "status_code": req.details.get("status_code"),
                "error_msg": req.details.get("error_message", req.summary),
                "endpoint": req.details.get("endpoint", req.signal),
                "failure_code": req.details.get("failure_code"),
            },
        )
        root_cause = run.output or "Production observation requires further investigation."
        incident_id = f"INC-{utc_now().strftime('%Y%m%d%H%M%S')}-{os.urandom(3).hex().upper()}"
        incident = ProductionIncidentModel(
            incident_id=incident_id,
            severity="CRITICAL" if status_upper == "CRITICAL" else "HIGH",
            status="OPEN",
            summary=req.summary,
            root_cause=root_cause,
            corrective_action="Create bounded corrective change, rerun focused regression and mandatory full regression, then re-enter the release gate.",
            evidence={
                "observation_id": observation_id,
                "agent_run_id": run.run_id,
                "signal": req.signal,
                "details": req.details,
            },
            source_sha=serving_sha,
        )
        db.add(incident)

    db.commit()
    return {
        "observation_id": observation_id,
        "incident_id": incident.incident_id if incident else None,
        "incident_created": incident is not None,
        "serving_sha": serving_sha,
        "status": "RECORDED",
    }


@router.get("/production/incidents", response_model=QaIncidentList, dependencies=[AUTHENTICATED])
def list_production_incidents(status: ShortQuery = None, limit: PageSize = 50, db: Session = Depends(get_db)):
    query = db.query(ProductionIncidentModel).order_by(ProductionIncidentModel.created_at.desc())
    if status:
        query = query.filter(ProductionIncidentModel.status == status.upper())
    records = query.limit(limit).all()
    return {
        "total": len(records),
        "incidents": [
            {
                "incident_id": r.incident_id,
                "severity": r.severity,
                "status": r.status,
                "summary": r.summary,
                "root_cause": r.root_cause,
                "corrective_action": r.corrective_action,
                "source_sha": r.source_sha,
                "created_at": isoformat_utc(r.created_at) if r.created_at else None,
                "resolved_at": isoformat_utc(r.resolved_at) if r.resolved_at else None,
            }
            for r in records
        ],
    }


@router.get(
    "/production/incidents/{incident_id}",
    response_model=QaIncident,
    responses={404: {"model": ErrorDetail}},
    dependencies=[AUTHENTICATED],
)
def get_production_incident(incident_id: str, db: Session = Depends(get_db)):
    record = db.query(ProductionIncidentModel).filter_by(incident_id=incident_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    return {
        "incident_id": record.incident_id,
        "severity": record.severity,
        "status": record.status,
        "summary": record.summary,
        "root_cause": record.root_cause,
        "corrective_action": record.corrective_action,
        "evidence": record.evidence,
        "source_sha": record.source_sha,
        "created_at": isoformat_utc(record.created_at) if record.created_at else None,
        "resolved_at": isoformat_utc(record.resolved_at) if record.resolved_at else None,
    }


class ResolveIncidentRequest(BaseModel):
    corrective_action: str = Field(..., min_length=5, max_length=5000)


@router.post(
    "/production/incidents/{incident_id}/resolve",
    response_model=QaIncidentResolution,
    responses={404: {"model": ErrorDetail}},
    dependencies=[INCIDENT_RESPONDERS],
)
def resolve_production_incident(
    incident_id: str,
    req: ResolveIncidentRequest,
    db: Session = Depends(get_db),
):
    record = db.query(ProductionIncidentModel).filter_by(incident_id=incident_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    record.status = "RESOLVED"
    record.corrective_action = req.corrective_action
    record.resolved_at = utc_now()
    db.commit()
    return {
        "incident_id": record.incident_id,
        "status": record.status,
        "resolved_at": isoformat_utc(record.resolved_at),
    }
