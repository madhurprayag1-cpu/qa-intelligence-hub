from datetime import datetime
from typing import Any, List
from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, Index, Integer, JSON, String, text
from sqlalchemy.orm import Mapped, mapped_column
from app.core.timeutil import utc_now
from app.db.database import Base


class QualityGateRunModel(Base):
    """Persistent storage for release quality gate execution telemetry and audit history."""

    __tablename__ = "quality_gate_runs"
    # Migration c8d9e0f1a2b3: "runs of one policy, newest first" index (replaces
    # the single-column policy_name index, its prefix) and CHECKs. qa-engine's
    # quality gate only returns PASSED or FAILED.
    __table_args__ = (
        Index("ix_quality_gate_runs_policy_name_created_at", "policy_name", text("created_at DESC")),
        CheckConstraint("status IN ('PASSED', 'FAILED')", name="ck_quality_gate_runs_status"),
        CheckConstraint("total_tests >= 0", name="ck_quality_gate_runs_total_tests_non_negative"),
        CheckConstraint("passed_tests >= 0", name="ck_quality_gate_runs_passed_tests_non_negative"),
        CheckConstraint("failed_tests >= 0", name="ck_quality_gate_runs_failed_tests_non_negative"),
        CheckConstraint("skipped_tests >= 0", name="ck_quality_gate_runs_skipped_tests_non_negative"),
        CheckConstraint("critical_defects >= 0", name="ck_quality_gate_runs_critical_defects_non_negative"),
        CheckConstraint("contract_failures >= 0", name="ck_quality_gate_runs_contract_failures_non_negative"),
        CheckConstraint(
            "security_vulnerabilities >= 0", name="ck_quality_gate_runs_security_vulnerabilities_non_negative"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    policy_name: Mapped[str] = mapped_column(String(64))
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="FAILED")
    pass_rate: Mapped[float] = mapped_column(Float, default=0.0)
    failure_rate: Mapped[float] = mapped_column(Float, default=0.0)
    total_tests: Mapped[int] = mapped_column(Integer, default=0)
    passed_tests: Mapped[int] = mapped_column(Integer, default=0)
    failed_tests: Mapped[int] = mapped_column(Integer, default=0)
    skipped_tests: Mapped[int] = mapped_column(Integer, default=0)
    critical_defects: Mapped[int] = mapped_column(Integer, default=0)
    contract_failures: Mapped[int] = mapped_column(Integer, default=0)
    security_vulnerabilities: Mapped[int] = mapped_column(Integer, default=0)
    rag_groundedness_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    violations: Mapped[List[str] | None] = mapped_column(JSON, nullable=True, default=list)
    signals: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
