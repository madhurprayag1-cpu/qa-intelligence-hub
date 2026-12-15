"""Response models for the healthcare router.

They describe exactly what the routes return today. POST /healthcare/patients,
/observations and /appointments echo the client's own FHIR resource back
(with any extra keys it sent), so they keep an open object schema.
"""
from typing import List, Optional

from pydantic import BaseModel


class HealthcarePatientSummary(BaseModel):
    """One row of GET /healthcare/patients.

    ``dob``, ``phone`` and ``owner_user_id`` are present only for the patient's
    owner and for admins; for anyone else the keys are absent (not null).
    """

    id: str
    mrn: str
    first_name: str
    last_name: str
    gender: str
    status: str
    dob: Optional[str] = None
    phone: Optional[str] = None
    owner_user_id: Optional[int] = None


class HealthcarePatientName(BaseModel):
    family: str
    given: List[str]


class HealthcareContactPoint(BaseModel):
    system: str
    value: str


class HealthcarePatient(BaseModel):
    """GET /healthcare/patients/{patient_id}: a FHIR R4 Patient with masked identifiers."""

    resourceType: str
    id: str
    active: bool
    name: List[HealthcarePatientName]
    gender: str
    birthDate: str
    telecom: List[HealthcareContactPoint]
    ssn_masked: Optional[str]
    phone_masked: Optional[str]
    owner_user_id: Optional[int]


class HealthcarePatientErasure(BaseModel):
    """DELETE /healthcare/patients/{patient_id}/personal-data."""

    id: str
    erased_fields: List[str]
    erased_at: str


class HealthcarePractitioner(BaseModel):
    """One synthetic practitioner in GET /healthcare/practitioners."""

    id: str
    name: str
    specialty: str


class HealthcareReference(BaseModel):
    reference: str


class HealthcareCoding(BaseModel):
    code: str
    display: str


class HealthcareCodeableConcept(BaseModel):
    coding: List[HealthcareCoding]


class HealthcareQuantity(BaseModel):
    value: float
    unit: Optional[str]


class HealthcareObservation(BaseModel):
    """One FHIR R4 Observation in GET /healthcare/observations."""

    resourceType: str
    id: str
    status: str
    code: HealthcareCodeableConcept
    subject: HealthcareReference
    effectiveDateTime: str
    valueQuantity: HealthcareQuantity


class HealthcareAppointmentParticipant(BaseModel):
    actor: HealthcareReference
    status: str


class HealthcareAppointment(BaseModel):
    """One FHIR R4 Appointment in GET /healthcare/appointments.

    ``start`` and ``end`` are the date-time texts the client sent, unchanged.
    """

    resourceType: str
    id: str
    status: str
    start: str
    end: str
    participant: List[HealthcareAppointmentParticipant]
