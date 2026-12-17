from datetime import datetime
from typing import List
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from app.core.timeutil import utc_now
from app.db.database import Base


class HealthcarePatientModel(Base):
    """Persistent storage for HL7 FHIR Release 4 Patient resources."""

    __tablename__ = "healthcare_patients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # MRN
    # FK to users.id (migration e6f7a8b9c0d1, gap-review S2).
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_healthcare_patients_owner_user_id_users"),
        nullable=True,
        index=True,
    )
    family_name: Mapped[str] = mapped_column(String(100), nullable=False)
    given_names: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    gender: Mapped[str] = mapped_column(String(20), nullable=False)
    birth_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    ssn_masked: Mapped[str | None] = mapped_column(String(20), nullable=True)
    phone_masked: Mapped[str | None] = mapped_column(String(30), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class HealthcareObservationModel(Base):
    """Persistent storage for HL7 FHIR Release 4 Clinical Observations (vital signs & labs)."""

    __tablename__ = "healthcare_observations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    patient_id: Mapped[str] = mapped_column(
        ForeignKey("healthcare_patients.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    loinc_code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    value_quantity: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="final")
    # The time exactly as the client sent it (ISO 8601); the API returns this text.
    effective_date_time: Mapped[str] = mapped_column(String(50), nullable=False)
    # The same time as a UTC timestamp, used for ordering. NULL when the text is
    # not an ISO 8601 date/time (FHIR also allows partial dates such as "2026-05").
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        # "Observations of one patient, in time order" (GET /healthcare/observations?patient_id=).
        Index("ix_healthcare_observations_patient_id_effective_at", "patient_id", "effective_at", "id"),
    )


class HealthcareAppointmentModel(Base):
    """Persistent storage for HL7 FHIR Release 4 Appointments."""

    __tablename__ = "healthcare_appointments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    patient_id: Mapped[str] = mapped_column(
        ForeignKey("healthcare_patients.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    practitioner_ref: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    service_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Start and end exactly as the client sent them (ISO 8601); the API returns this text.
    start_time: Mapped[str] = mapped_column(String(50), nullable=False)
    end_time: Mapped[str] = mapped_column(String(50), nullable=False)
    # The same times as UTC timestamps: conflict checks, ordering and, on
    # PostgreSQL, the exclusion constraint ex_healthcare_appointments_practitioner_no_overlap
    # (migration d1e2f3a4b5c6) that refuses overlapping active bookings of one
    # practitioner. NULL only on old rows whose text could not be parsed.
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="booked", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
