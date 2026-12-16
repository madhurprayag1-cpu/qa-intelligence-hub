"""Models of the quality gate router (``/quality-gate``), roadmap P2-11.

The routes were already typed; their models live here now, unchanged (the
router re-exports them under their old import path). ``QualityPolicySchema``
is both the response of GET /quality-gate/policies and the ``custom_policy``
a client may send to POST /quality-gate/evaluate.
"""

from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, Field

ShortText = Annotated[str, Field(max_length=100)]


class QualityPolicySchema(BaseModel):
    name: ShortText = "PRODUCTION_STRICT"
    min_pass_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    max_failure_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    max_critical_defects: int = Field(default=0, ge=0)
    min_rag_groundedness: float = Field(default=0.85, ge=0.0, le=1.0)
    min_rag_context_relevance: float = Field(default=0.80, ge=0.0, le=1.0)
    min_rag_citation_accuracy: float = Field(default=0.85, ge=0.0, le=1.0)
    min_rag_truthful_refusal: float = Field(default=0.90, ge=0.0, le=1.0)
    max_contract_failures: int = Field(default=0, ge=0)
    max_security_vulnerabilities: int = Field(default=0, ge=0)
    max_critical_security_vulnerabilities: int = Field(default=0, ge=0)
    max_pci_dss_violations: int = Field(default=0, ge=0)
    min_security_compliance_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    max_flaky_tests: int = Field(default=0, ge=0)
    min_total_tests: int = Field(default=1, ge=0)


class QualityGateResponse(BaseModel):
    run_id: Optional[str] = None
    passed: bool
    status: str
    policy_name: str
    pass_rate: float
    failure_rate: float
    total: int
    passed_tests: int
    failed_tests: int
    skipped: int
    violations: List[str]
    signals: Dict[str, Any]
    evaluated_at: str


class QualityGateOverrideResponse(BaseModel):
    approved: bool
    override_by: str
    override_role: str
    target_release: str
    reason: str
    audit_timestamp: str
