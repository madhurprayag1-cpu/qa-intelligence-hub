"""Healthcare Clinical REST API & SUT Router.

Adheres strictly to AGENTS.md Sections 8, 9, 13, 21 and Phase 1B Blueprint:
- Synthetic SUT endpoints for resources shaped like HL7 FHIR R4 Patient, Observation, and Appointment.
- SSN and phone masking, clinical validation, and pediatric dosage calculation.
- PostgreSQL (SQLAlchemy) is the source of truth for every read. IDs the server
  makes are random and checked against the database (roadmap P1-3), so a cold
  start never reuses one; the in-memory lists only keep the recent write echoes.
- POST bodies are typed FHIR-shaped models with input caps, and the three POST
  routes declare their response models (roadmap P1-2, P2-9, P2-11).
- Times are kept twice: the text the client sent (returned unchanged) and a UTC
  timestamp (roadmap P2-7). Practitioner double-booking is refused by the
  router and, on PostgreSQL, by an exclusion constraint, so two app instances
  racing for one slot cannot both win (gap review S3): the loser gets 409.
- Tenant isolation with owner_user_id (roadmap P1-2): a caller reads or changes a
  patient's records only if they own the patient, or they are an admin or a
  clinician (practitioner role). Records of other users answer 404.
- Database errors on reads answer 503 and are logged; they never fall back to
  an unscoped in-memory list (roadmap P1-1).
- Realistic defect injection hooks for QA demonstration (DEF-HC-001 through DEF-HC-006).
  resolve_defect() maps the X-Simulate-Defect header to exactly one registry
  defect, so each code fires the defect GET /healthcare/defects documents for
  it and no other (roadmap P2-1).
"""

import logging
import secrets
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List, Optional, Sequence
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import AfterValidator, ValidationError
from pydantic_core import PydanticCustomError
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.timeutil import isoformat_utc, isoformat_utc_z, utc_now
from app.core.auth import User, get_current_domain_user, get_current_user
from app.core.concurrency import serialized
from app.core.errors import require_finite, unprocessable
from app.core.ownership import assert_owner_or_role, is_privileged
from app.core.phone_masking import PHONE_CONTACT_SYSTEMS
from app.db.database import get_db
from app.models.healthcare import (
    HealthcareAppointmentModel,
    HealthcareObservationModel,
    HealthcarePatientModel,
)
from app.routers._domain_common import clear_stores, defect_catalog, resolve_registry_defect, store_lock
from app.schemas.common import ErrorDetail
from app.schemas.defect import DefectSummary
from app.schemas.healthcare import (
    ID_MAX_LENGTH,
    REFERENCE_MAX_LENGTH,
    HealthcareAppointment,
    HealthcareAppointmentInput,
    HealthcareAppointmentRecord,
    HealthcareObservation,
    HealthcareObservationInput,
    HealthcareObservationRecord,
    HealthcarePatient,
    HealthcarePatientErasure,
    HealthcarePatientInput,
    HealthcarePatientRecord,
    HealthcarePatientSummary,
    HealthcarePractitioner,
)
from domains.healthcare.defects import HEALTHCARE_DEFECT_REGISTRY, HealthcareDefectType
from domains.healthcare.factories import ClinicalDosageCalculator
from domains.healthcare.models import (
    FHIRAddress,
    FHIRAppointment,
    FHIRAppointmentParticipant,
    FHIRCodeableConcept,
    FHIRCoding,
    FHIRHumanName,
    FHIRIdentifier,
    FHIRObservation,
    FHIRPatient,
    FHIRQuantity,
    FHIRTelecom,
    HIPAAMasker,
    PediatricDosageRequest,
    PediatricDosageResponse,
)

router = APIRouter(prefix="/healthcare", tags=["healthcare-domain"])
logger = logging.getLogger("qahub.healthcare")

# Serialises handlers that mutate this module's in-memory stores (see app.core.concurrency).
_STORE_LOCK = store_lock()

# Hermetic in-memory store for synthetic healthcare SUT execution
_PATIENT_STORE: Dict[str, Dict[str, Any]] = {}
_OBSERVATION_STORE: List[Dict[str, Any]] = []
_APPOINTMENT_STORE: List[Dict[str, Any]] = []

SYNTHETIC_PRACTITIONERS = [
    {"id": "Practitioner/DR-CHEN-01", "name": "Dr. Sarah Chen, MD", "specialty": "Cardiology"},
    {"id": "Practitioner/DR-PATEL-02", "name": "Dr. Michael Patel, MD", "specialty": "Pediatrics"},
    {"id": "Practitioner/DR-KIM-03", "name": "Dr. Elena Kim, MD", "specialty": "General Practice"},
    {"id": "Practitioner/DR-GOMEZ-04", "name": "Dr. Carlos Gomez, MD", "specialty": "Neurology"},
]

# Roles that may read and change any patient's clinical records (admin always may).
# "practitioner" is the demo's assigned-clinician role (X-User-Role: practitioner_assigned).
CLINICAL_ROLES = frozenset({"practitioner", "practitioner_assigned"})
# Roles that are refused a patient record outright (403), before any ownership check.
DENIED_ROLES = frozenset({"unauthorized", "passenger", "guest"})

# Appointment statuses that free the practitioner's slot. Keep in step with the
# WHERE clause of the exclusion constraint (migration d1e2f3a4b5c6).
FREE_SLOT_STATUSES = ("cancelled", "entered-in-error")
DEFAULT_PRACTITIONER_REF = "Practitioner/DR-CHEN-01"
# SQLSTATE exclusion_violation: the practitioner overlap constraint refused a row.
EXCLUSION_VIOLATION = "23P01"

LIST_LIMIT_DEFAULT = 50
LIST_LIMIT_MAX = 200
# Largest OFFSET the database can hold (a signed 64-bit integer).
LIST_OFFSET_MAX = 2**63 - 1
DB_UNAVAILABLE_DETAIL = "Healthcare records are temporarily unavailable. Retry later."

# Server-made IDs: prefix + 12 random hex digits (roadmap P1-3).
PATIENT_ID_PREFIX = "MRN-HC-"
OBSERVATION_ID_PREFIX = "OBS-"
APPOINTMENT_ID_PREFIX = "APPT-HC-"
_NEW_ID_ATTEMPTS = 5

# Dosage request texts are only echoed, never stored; capped in the handler (P2-9)
# so the shared PediatricDosageRequest schema stays as it is.
DOSAGE_TEXT_CAPS = {"patient_id": ID_MAX_LENGTH, "drug_name": 200}


# Every field name of the FHIR models. Any other name in an error location is a key the caller chose.
_FHIR_FIELD_NAMES = frozenset(
    name
    for model in (
        FHIRAddress,
        FHIRAppointment,
        FHIRAppointmentParticipant,
        FHIRCodeableConcept,
        FHIRCoding,
        FHIRHumanName,
        FHIRIdentifier,
        FHIRObservation,
        FHIRPatient,
        FHIRQuantity,
        FHIRTelecom,
    )
    for name in model.model_fields
)


def resolve_defect(header_value: Optional[str]) -> Optional[HealthcareDefectType]:
    """Map an X-Simulate-Defect header to the one Healthcare registry defect it names (roadmap P2-1).

    Accepts a HEALTHCARE_DEFECT_REGISTRY key (``CLINICAL_DOSAGE_ROUNDING_ERROR``)
    or that entry's own code (``DEF-HC-004``). Anything else, including other
    domains' codes, injects nothing.
    """
    return resolve_registry_defect(header_value, HEALTHCARE_DEFECT_REGISTRY, HealthcareDefectType)


def _random_id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(6).upper()}"


def _new_id(db: Session, model: Any, prefix: str) -> str:
    """A random ID (prefix + 12 hex digits) that no row of ``model`` has yet.

    IDs used to be len(in-memory store) + 1, which repeats after every cold
    start and on every other instance (roadmap P1-3). Random IDs do not; the
    database check makes a collision impossible rather than only unlikely.
    """
    for _ in range(_NEW_ID_ATTEMPTS):
        candidate = _random_id(prefix)
        if db.get(model, candidate) is None:
            return candidate
    raise RuntimeError(f"could not make a free {prefix} ID after {_NEW_ID_ATTEMPTS} attempts")


def parse_utc_instant(value: Any) -> Optional[datetime]:
    """Reads an ISO 8601 date/time as an aware UTC datetime; None if it is not one.

    A time without an offset is read as UTC. The migration's backfill reads the
    old text columns the same way. Raises OverflowError when the UTC time falls
    outside the years 1 to 9999.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_instant_of(resource: str, field: str, value: Any) -> Optional[datetime]:
    """``parse_utc_instant`` for a body field: 422 when its UTC time has no calendar date."""
    try:
        return parse_utc_instant(value)
    except OverflowError:
        raise unprocessable(
            f"FHIR R4 {resource} Contract Validation Failure: {field} is outside the years 1 to 9999 in UTC",
            loc=("body", field),
        ) from None


def _refuse_nul(value: str, loc: Sequence[str | int]) -> None:
    """422 for an ID with a NUL character: PostgreSQL text cannot hold one, so no record has it."""
    if "\x00" in value:
        raise unprocessable(f"{loc[-1]} must not contain a NUL character", loc=loc)


def reset_healthcare_store() -> None:
    """Resets in-memory stores for hermetic test execution."""
    clear_stores(_PATIENT_STORE, _OBSERVATION_STORE, _APPOINTMENT_STORE)


def _limit_param() -> Any:
    return Query(
        default=LIST_LIMIT_DEFAULT,
        ge=1,
        le=LIST_LIMIT_MAX,
        description=f"Maximum number of items to return (default {LIST_LIMIT_DEFAULT}, max {LIST_LIMIT_MAX}).",
    )


def _offset_fits_database(value: int) -> int:
    if value > LIST_OFFSET_MAX:
        raise PydanticCustomError(
            "less_than_equal", "Input should be less than or equal to {le}", {"le": LIST_OFFSET_MAX}
        )
    return value


# 422 for an offset the database would refuse. A validator, not ``le``, so the published schema stays as it is.
ListOffset = Annotated[
    int,
    Query(ge=0, description="Number of items to skip before the first returned item."),
    AfterValidator(_offset_fits_database),
]


def _db_unavailable(request: Request, action: str, db: Session) -> HTTPException:
    """Logs a database failure with the request ID and returns the 503 to raise."""
    try:
        db.rollback()
    except SQLAlchemyError:
        pass
    logger.error(
        "healthcare %s failed: database error",
        action,
        exc_info=True,
        extra={"request_id": getattr(request.state, "request_id", None), "path": request.url.path},
    )
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DB_UNAVAILABLE_DETAIL)


def _invalid_fhir(resource: str, exc: ValidationError) -> HTTPException:
    """The 422 for a resource that breaks its FHIR model: each field and the rule it broke.

    The sent values are left out because they can be patient data. That covers
    keys the caller chose: a location stops before the first one.
    """
    errors: Dict[Any, Dict[str, Any]] = {}
    for error in exc.errors(include_url=False, include_context=False, include_input=False):
        field: List[Any] = []
        for part in error["loc"]:
            if isinstance(part, str) and part not in _FHIR_FIELD_NAMES:
                break
            field.append(part)
        name = ".".join(str(part) for part in field)
        message = f"FHIR R4 {resource} Contract Validation Failure: {name}: {error['msg']}"
        errors.setdefault((message, error["type"]), {"loc": ["body", *field], "msg": message, "type": error["type"]})
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=list(errors.values()))


def _commit(db: Session, request: Request, action: str) -> None:
    """Commits a write. Value and constraint errors go to the app-wide 422/409
    handlers; any other database error is a 503, never a silent success."""
    try:
        db.commit()
    except (DataError, IntegrityError):
        db.rollback()
        raise
    except SQLAlchemyError:
        raise _db_unavailable(request, action, db)


def _get_patient_row(
    db: Session, request: Request, patient_id: str, loc: Sequence[str | int] = ("path", "patient_id")
) -> Optional[HealthcarePatientModel]:
    """The patient, or None. ``loc`` names the request field that holds the ID."""
    _refuse_nul(patient_id, loc)
    try:
        return db.get(HealthcarePatientModel, patient_id)
    except SQLAlchemyError:
        raise _db_unavailable(request, "patient lookup", db)


def _new_id_or_503(db: Session, request: Request, model: Any, prefix: str) -> str:
    try:
        return _new_id(db, model, prefix)
    except SQLAlchemyError:
        raise _db_unavailable(request, "id lookup", db)


def _patient_not_found(patient_id: str) -> str:
    return f"Patient with MRN '{patient_id}' not found."


def _assert_patient_access(user: User, patient: HealthcarePatientModel) -> None:
    """404 unless the caller owns the patient, is an admin or is a clinician."""
    assert_owner_or_role(
        user,
        patient.owner_user_id,
        privileged_roles=CLINICAL_ROLES,
        not_found_detail=_patient_not_found(patient.id),
    )


def _owned_patient_ids(user: User):
    return select(HealthcarePatientModel.id).where(HealthcarePatientModel.owner_user_id == user.id)


def _patient_ref(reference: Any) -> str:
    return str(reference or "").replace("Patient/", "", 1)


def _patient_list_item(patient: HealthcarePatientModel, full_detail: bool) -> Dict[str, Any]:
    """One row of GET /healthcare/patients.

    Every viewer gets what the patient picker needs (MRN, name, gender, status).
    Birth date, masked phone and owner id go only to the patient's owner and to
    admins. Email is never sent in the list.
    """
    item: Dict[str, Any] = {
        "id": patient.id,
        "mrn": patient.id,
        "first_name": patient.given_names[0] if patient.given_names else "",
        "last_name": patient.family_name,
        "gender": patient.gender,
        "status": "active" if patient.active else "inactive",
    }
    if full_detail:
        item["dob"] = patient.birth_date
        item["phone"] = HIPAAMasker.mask_phone(patient.phone_masked) if patient.phone_masked else None
        item["owner_user_id"] = patient.owner_user_id
    return item


def _patient_resource(patient: HealthcarePatientModel) -> Dict[str, Any]:
    """GET /healthcare/patients/{id}: FHIR Patient for the owner, an admin or a clinician.

    The SSN is only ever returned masked to its last four digits (***-**-NNNN);
    the raw SSN is never stored or returned.
    """
    telecom: List[Dict[str, str]] = []
    if patient.phone_masked:
        telecom.append({"system": "phone", "value": HIPAAMasker.mask_phone(patient.phone_masked)})
    if patient.email:
        telecom.append({"system": "email", "value": patient.email})
    return {
        "resourceType": "Patient",
        "id": patient.id,
        "active": patient.active,
        "name": [{"family": patient.family_name, "given": list(patient.given_names or [])}],
        "gender": patient.gender,
        "birthDate": patient.birth_date,
        "telecom": telecom,
        "ssn_masked": HIPAAMasker.mask_ssn(patient.ssn_masked) if patient.ssn_masked else None,
        "phone_masked": HIPAAMasker.mask_phone(patient.phone_masked) if patient.phone_masked else None,
        "owner_user_id": patient.owner_user_id,
    }


def _observation_resource(o: HealthcareObservationModel) -> Dict[str, Any]:
    return {
        "resourceType": "Observation",
        "id": o.id,
        "status": o.status,
        "code": {"coding": [{"code": o.loinc_code, "display": o.display_name}]},
        "subject": {"reference": f"Patient/{o.patient_id}"},
        "effectiveDateTime": o.effective_date_time,
        "valueQuantity": {"value": float(o.value_quantity) if o.value_quantity else 0.0, "unit": o.unit},
    }


def _appointment_resource(a: HealthcareAppointmentModel) -> Dict[str, Any]:
    return {
        "resourceType": "Appointment",
        "id": a.id,
        "status": a.status,
        "start": a.start_time,
        "end": a.end_time,
        "participant": [
            {"actor": {"reference": f"Patient/{a.patient_id}"}, "status": "accepted"},
            {"actor": {"reference": a.practitioner_ref}, "status": "accepted"},
        ],
    }


@router.post(
    "/patients",
    status_code=status.HTTP_201_CREATED,
    response_model=HealthcarePatientRecord,
    # The echo carries only the keys the client sent (plus id, ssn_masked, phone_masked).
    response_model_exclude_unset=True,
)
@serialized(_STORE_LOCK)
def create_patient(
    patient_body: HealthcarePatientInput,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Ingests and validates a synthetic HL7 FHIR Release 4 Patient resource.
    Persists to PostgreSQL with tenant isolation (owner_user_id). Updating an
    existing MRN needs its owner, an admin or a clinician (404 otherwise).
    A raw SSN (ssn_raw) is masked to its last four digits and never stored or returned.
    Supports defect simulation:
    - FHIR_SCHEMA_VALIDATION_FAILURE: Bypasses schema validation, permitting invalid/empty names.
    - PHI_EXPOSURE_UNMASKED_SSN: Leaks unmasked 9-digit SSN in the response.
    """
    defect = resolve_defect(x_simulate_defect)
    is_schema_defect = defect is HealthcareDefectType.FHIR_SCHEMA_VALIDATION_FAILURE
    is_phi_defect = defect is HealthcareDefectType.PHI_EXPOSURE_UNMASKED_SSN

    patient_data: Dict[str, Any] = patient_body.model_dump(exclude_unset=True)
    patient_id = patient_data.get("id") or _new_id_or_503(db, request, HealthcarePatientModel, PATIENT_ID_PREFIX)
    stored = dict(patient_data)
    stored["id"] = patient_id
    raw_ssn = stored.pop("ssn_raw", None)

    # Contract Schema Validation
    if not is_schema_defect:
        try:
            FHIRPatient.model_validate(stored)
        except ValidationError as exc:
            raise _invalid_fhir("Patient", exc) from None

    # HIPAA Safe Harbor Masking. The database only ever holds the masked SSN.
    masked_ssn = HIPAAMasker.mask_ssn(raw_ssn or patient_data.get("ssn_masked"))
    stored["ssn_masked"] = (raw_ssn or "123-45-6789") if is_phi_defect else masked_ssn

    raw_phone = None
    email = None
    telecom = []
    for tc in stored.get("telecom") or []:
        if not isinstance(tc, dict):
            continue
        tc = dict(tc)
        if tc.get("system") == "phone":
            raw_phone = tc.get("value")
            tc["value"] = HIPAAMasker.mask_phone(raw_phone)
        elif tc.get("system") in PHONE_CONTACT_SYSTEMS:
            # sms / fax / pager numbers are phone numbers too: keep the masked form only.
            tc["value"] = HIPAAMasker.mask_phone(tc.get("value"))
        elif tc.get("system") == "email":
            email = tc.get("value")
        telecom.append(tc)
    if "telecom" in stored:
        stored["telecom"] = telecom
    stored["phone_masked"] = HIPAAMasker.mask_phone(raw_phone)

    existing = _get_patient_row(db, request, patient_id, loc=("body", "id"))
    if existing is not None:
        _assert_patient_access(current_user, existing)

    # Database Persistence
    names = patient_data.get("name") or []
    first_name = names[0] if isinstance(names, list) and names and isinstance(names[0], dict) else {}
    family_name = first_name.get("family") or "Patient"
    given_names = first_name.get("given") or ["Synthetic"]
    birth_date = patient_data.get("birthDate") or patient_data.get("dob") or "1980-01-01"
    gender = patient_data.get("gender") or "unknown"
    phone_masked = HIPAAMasker.mask_phone(raw_phone) if raw_phone else None

    if existing is not None:
        existing.family_name = family_name
        existing.given_names = given_names
        existing.birth_date = birth_date
        existing.gender = gender
        existing.phone_masked = phone_masked
        existing.email = email
        existing.ssn_masked = masked_ssn
        existing.active = True
    else:
        db.add(
            HealthcarePatientModel(
                id=patient_id,
                owner_user_id=current_user.id,
                family_name=family_name,
                given_names=given_names,
                gender=gender,
                birth_date=birth_date,
                ssn_masked=masked_ssn,
                phone_masked=phone_masked,
                email=email,
                active=True,
            )
        )
    _commit(db, request, "patient write")

    _PATIENT_STORE[patient_id] = stored
    return stored


@router.get(
    "/patients",
    response_model=List[HealthcarePatientSummary],
    # Owner-only keys (dob, phone, owner_user_id) stay absent for other viewers.
    response_model_exclude_unset=True,
)
def list_patients(
    request: Request,
    limit: int = _limit_param(),
    offset: ListOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists patients, ordered by MRN and paginated (limit/offset).

    A clinician or admin sees every patient; anyone else sees only patients they
    own. Each row carries MRN, name, gender and status; birth date, masked phone
    and owner id are added only for the patient's owner and for admins. Email is
    never listed. Fetch GET /healthcare/patients/{patient_id} for the full record.
    """
    try:
        query = db.query(HealthcarePatientModel)
        if not is_privileged(current_user, CLINICAL_ROLES):
            query = query.filter(HealthcarePatientModel.owner_user_id == current_user.id)
        patients = query.order_by(HealthcarePatientModel.id).offset(offset).limit(limit).all()
    except SQLAlchemyError:
        raise _db_unavailable(request, "patient list", db)

    is_admin = current_user.role == "admin"
    return [_patient_list_item(p, full_detail=is_admin or p.owner_user_id == current_user.id) for p in patients]


@router.get("/patients/{patient_id}", response_model=HealthcarePatient, responses={404: {"model": ErrorDetail}})
def get_patient(
    patient_id: str,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_user_role: Optional[str] = Header(default="practitioner_assigned", alias="X-User-Role"),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Retrieves a synthetic patient record with SSN and phone masked, for the
    patient's owner, an admin or a clinician (404 for anyone else). The SSN is
    returned masked to its last four digits only.
    Supports defect simulation:
    - IDOR_PATIENT_RECORD_ACCESS: Permits access to unauthorized roles.
    """
    db_patient = _get_patient_row(db, request, patient_id)
    if db_patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_patient_not_found(patient_id))

    is_idor_defect = resolve_defect(x_simulate_defect) is HealthcareDefectType.IDOR_PATIENT_RECORD_ACCESS

    if not is_idor_defect:
        effective_role = current_user.role if current_user.role != "passenger" else x_user_role
        if effective_role in DENIED_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: Clinician not authorized for requested patient medical record.",
            )
        _assert_patient_access(current_user, db_patient)

    return _patient_resource(db_patient)


@router.delete("/patients/{patient_id}/personal-data", response_model=HealthcarePatientErasure)
@serialized(_STORE_LOCK)
def erase_patient_personal_data(
    patient_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Erases the personal data of one patient record (right to erasure).

    Only the patient's owner or an admin may call it, with a bearer token (404
    for anyone else). Name, birth date, email, phone, SSN and gender are blanked
    on that one record; the MRN and the clinical observations and appointments
    linked to it are kept. Calling it again is harmless.
    """
    patient = _get_patient_row(db, request, patient_id)
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_patient_not_found(patient_id))
    assert_owner_or_role(
        current_user,
        patient.owner_user_id,
        privileged_roles=(),
        not_found_detail=_patient_not_found(patient_id),
    )

    patient.family_name = ""
    patient.given_names = []
    patient.birth_date = ""
    patient.gender = "unknown"
    patient.email = None
    patient.phone_masked = None
    patient.ssn_masked = None
    _commit(db, request, "personal data erase")
    _PATIENT_STORE.pop(patient_id, None)
    logger.info(
        "healthcare patient personal data erased",
        # The patient ID is left out on purpose: erase logs must not carry patient identifiers.
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return {
        "id": patient_id,
        "erased_fields": ["name", "birthDate", "gender", "email", "phone", "ssn"],
        "erased_at": isoformat_utc_z(utc_now()),
    }


@router.get("/practitioners", response_model=List[HealthcarePractitioner])
async def list_practitioners() -> List[Dict[str, Any]]:
    """Returns catalog of available clinical practitioners for scheduling."""
    return SYNTHETIC_PRACTITIONERS


@router.post(
    "/observations",
    status_code=status.HTTP_201_CREATED,
    response_model=HealthcareObservationRecord,
    response_model_exclude_unset=True,
)
@serialized(_STORE_LOCK)
def record_observation(
    observation_body: HealthcareObservationInput,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Records and validates an HL7 FHIR Release 4 Observation (e.g. vital signs, labs).
    Persists to PostgreSQL with patient foreign key and tenant isolation: only the
    patient's owner, an admin or a clinician may record it (404 otherwise). An
    unknown patient MRN creates a placeholder patient owned by the caller.
    """
    observation_data: Dict[str, Any] = observation_body.model_dump(exclude_unset=True)
    obs_id = observation_data.get("id") or _new_id_or_503(
        db, request, HealthcareObservationModel, OBSERVATION_ID_PREFIX
    )
    stored = dict(observation_data)
    stored["id"] = obs_id
    if "valueQuantity" in stored and isinstance(stored["valueQuantity"], dict):
        vq = dict(stored["valueQuantity"])
        if not vq.get("code"):
            vq["code"] = vq.get("unit", "")
        stored["valueQuantity"] = vq

    try:
        FHIRObservation.model_validate(stored)
    except ValidationError as exc:
        raise _invalid_fhir("Observation", exc) from None

    codings = (observation_data.get("code") or {}).get("coding") or [{}]
    coding = codings[0] if isinstance(codings[0], dict) else {}
    if coding.get("display", "") is None:
        raise unprocessable(
            "FHIR R4 Observation Contract Validation Failure: code.coding.0.display must be text or left out",
            loc=("body", "code", "coding", 0, "display"),
        )

    subj = observation_data.get("subject") or {}
    patient_ref = _patient_ref(subj.get("reference"))
    patient_loc: Sequence[str] = ("body", "subject", "reference")
    if not patient_ref:
        patient_ref = _patient_ref(observation_data.get("patient_id"))
        patient_loc = ("body", "patient_id")
    if not patient_ref:
        raise unprocessable(
            "FHIR R4 Observation Contract Validation Failure: subject.reference must name a Patient",
            loc=("body", "subject", "reference"),
        )

    effective_text = observation_data.get("effectiveDateTime", isoformat_utc(utc_now()))
    effective_at = _utc_instant_of("Observation", "effectiveDateTime", effective_text)

    patient = _get_patient_row(db, request, patient_ref, loc=patient_loc)
    if patient is not None:
        _assert_patient_access(current_user, patient)

    val_q = observation_data.get("valueQuantity") or {}

    try:
        if patient is None:
            db.add(
                HealthcarePatientModel(
                    id=patient_ref,
                    owner_user_id=current_user.id,
                    family_name="Patient",
                    given_names=["Auto"],
                    gender="unknown",
                    birth_date="1990-01-01",
                )
            )
            db.flush()
        db.add(
            HealthcareObservationModel(
                id=obs_id,
                patient_id=patient_ref,
                loinc_code=coding.get("code", "LOINC-UNK"),
                display_name=coding.get("display", "Clinical Observation"),
                value_quantity=float(val_q.get("value") or 0.0),
                unit=val_q.get("unit", ""),
                status=observation_data.get("status", "final"),
                effective_date_time=effective_text,
                effective_at=effective_at,
            )
        )
    except (DataError, IntegrityError):
        db.rollback()
        raise
    except SQLAlchemyError:
        raise _db_unavailable(request, "observation write", db)
    _commit(db, request, "observation write")

    _OBSERVATION_STORE.append(stored)
    return stored


@router.get("/observations", response_model=List[HealthcareObservation])
def list_observations(
    request: Request,
    patient_id: Optional[str] = Query(
        default=None,
        description=(
            "Filter by Patient reference (e.g. MRN-HC-100000), "
            f"at most {REFERENCE_MAX_LENGTH} characters (422 otherwise)."
        ),
    ),
    limit: int = _limit_param(),
    offset: ListOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists clinical observations, paginated (limit/offset).

    With patient_id: that patient's observations, for its owner, an admin or a
    clinician (404 for anyone else or an unknown patient). Without patient_id: a
    clinician or admin sees every observation; anyone else only those of
    patients they own.
    """
    if patient_id is not None and len(patient_id) > REFERENCE_MAX_LENGTH:
        raise unprocessable(
            f"patient_id must be at most {REFERENCE_MAX_LENGTH} characters.",
            loc=("query", "patient_id"),
            error_type="string_too_long",
        )
    _refuse_nul(patient_id or "", ("query", "patient_id"))
    try:
        query = db.query(HealthcareObservationModel)
        if patient_id:
            target_id = _patient_ref(patient_id)
            patient = db.get(HealthcarePatientModel, target_id)
            if patient is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_patient_not_found(target_id))
            _assert_patient_access(current_user, patient)
            query = query.filter(HealthcareObservationModel.patient_id == target_id)
        elif not is_privileged(current_user, CLINICAL_ROLES):
            query = query.filter(HealthcareObservationModel.patient_id.in_(_owned_patient_ids(current_user)))
        observations = (
            query.order_by(HealthcareObservationModel.effective_at.asc().nulls_last(), HealthcareObservationModel.id)
            .offset(offset)
            .limit(limit)
            .all()
        )
    except SQLAlchemyError:
        raise _db_unavailable(request, "observation list", db)
    return [_observation_resource(o) for o in observations]


def _find_practitioner_clash(
    db: Session, request: Request, practitioner_ref: str, start_at: datetime, end_at: datetime
) -> Optional[HealthcareAppointmentModel]:
    """An active booking of the practitioner whose [start, end) overlaps the given one."""
    if end_at <= start_at:
        return None  # an empty range overlaps nothing (same rule as tstzrange)
    try:
        return (
            db.query(HealthcareAppointmentModel)
            .filter(
                HealthcareAppointmentModel.practitioner_ref == practitioner_ref,
                HealthcareAppointmentModel.status.notin_(FREE_SLOT_STATUSES),
                HealthcareAppointmentModel.start_at < end_at,
                HealthcareAppointmentModel.end_at > start_at,
            )
            .order_by(HealthcareAppointmentModel.start_at, HealthcareAppointmentModel.id)
            .first()
        )
    except SQLAlchemyError:
        raise _db_unavailable(request, "appointment conflict check", db)


def _practitioner_conflict(practitioner_ref: str, clash: Optional[HealthcareAppointmentModel]) -> HTTPException:
    if clash is None:
        detail = (
            f"Practitioner calendar conflict: Practitioner '{practitioner_ref}' is already booked in this time slot."
        )
    else:
        detail = (
            f"Practitioner calendar conflict: Practitioner '{practitioner_ref}' "
            f"is already booked between {clash.start_time} and {clash.end_time}."
        )
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _is_overlap_violation(exc: IntegrityError) -> bool:
    orig = exc.orig
    return (getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)) == EXCLUSION_VIOLATION


@router.post(
    "/appointments",
    status_code=status.HTTP_201_CREATED,
    response_model=HealthcareAppointmentRecord,
    response_model_exclude_unset=True,
)
@serialized(_STORE_LOCK)
def schedule_appointment(
    appointment_body: HealthcareAppointmentInput,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Schedules an outpatient appointment with practitioner concurrency checks.
    Persists to PostgreSQL with tenant isolation: only the patient's owner, an
    admin or a clinician may book for a patient (404 otherwise).
    Supports defect simulation:
    - CONCURRENT_APPOINTMENT_DOUBLE_BOOKING: Bypasses calendar conflict check, permitting double booking.
    """
    appointment_data: Dict[str, Any] = appointment_body.model_dump(exclude_unset=True)
    appt_id = appointment_data.get("id") or _new_id_or_503(
        db, request, HealthcareAppointmentModel, APPOINTMENT_ID_PREFIX
    )
    stored = dict(appointment_data)
    stored["id"] = appt_id

    try:
        FHIRAppointment.model_validate(stored)
    except ValidationError as exc:
        raise _invalid_fhir("Appointment", exc) from None

    new_start = appointment_data.get("start")
    new_end = appointment_data.get("end")
    start_at = _utc_instant_of("Appointment", "start", new_start)
    end_at = _utc_instant_of("Appointment", "end", new_end)
    if start_at is None or end_at is None:
        raise unprocessable(
            "FHIR R4 Appointment Contract Validation Failure: start and end must be ISO 8601 date-times",
            loc=("body", "start" if start_at is None else "end"),
        )
    if end_at < start_at:
        raise unprocessable(
            "FHIR R4 Appointment Contract Validation Failure: end must not be before start",
            loc=("body", "end"),
        )

    # Extract practitioner and patient references
    practitioner_ref = None
    patient_ref = None
    for position, p in enumerate(appointment_data.get("participant", [])):
        actor_ref = (p.get("actor") or {}).get("reference", "")
        _refuse_nul(actor_ref, ("body", "participant", position, "actor", "reference"))
        if practitioner_ref is None and "Practitioner" in actor_ref:
            practitioner_ref = actor_ref
        if patient_ref is None and "Patient" in actor_ref:
            patient_ref = _patient_ref(actor_ref)
    if not patient_ref:
        patient_ref = f"MRN-HC-{current_user.id}"
    practitioner_ref = practitioner_ref or DEFAULT_PRACTITIONER_REF

    patient = _get_patient_row(db, request, patient_ref)
    if patient is not None:
        _assert_patient_access(current_user, patient)

    is_double_booking_defect = (
        resolve_defect(x_simulate_defect) is HealthcareDefectType.CONCURRENT_APPOINTMENT_DOUBLE_BOOKING
    )

    # Fast path: refuse a slot that overlaps a committed booking of the same
    # practitioner. Two instances can both pass this read; on PostgreSQL the
    # exclusion constraint then refuses the second insert (handled below).
    if not is_double_booking_defect:
        db_clash = _find_practitioner_clash(db, request, practitioner_ref, start_at, end_at)
        if db_clash is not None:
            raise _practitioner_conflict(practitioner_ref, db_clash)

    try:
        if patient is None:
            db.add(
                HealthcarePatientModel(
                    id=patient_ref,
                    owner_user_id=current_user.id,
                    family_name="Patient",
                    given_names=["Auto"],
                    gender="unknown",
                    birth_date="1990-01-01",
                )
            )
            db.flush()
        db.add(
            HealthcareAppointmentModel(
                id=appt_id,
                patient_id=patient_ref,
                practitioner_ref=practitioner_ref,
                service_type="General Practice",
                start_time=new_start,
                end_time=new_end,
                start_at=start_at,
                end_at=end_at,
                status="booked",
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if not _is_overlap_violation(exc):
            raise
        if is_double_booking_defect:
            # The simulated defect skips the router's check, but the database
            # still refuses the overlapping row: nothing is stored.
            logger.warning(
                "healthcare simulated double booking refused by the database; not stored",
                extra={"request_id": getattr(request.state, "request_id", None)},
            )
            _APPOINTMENT_STORE.append(stored)
            return stored
        raise _practitioner_conflict(
            practitioner_ref, _find_practitioner_clash(db, request, practitioner_ref, start_at, end_at)
        )
    except DataError:
        db.rollback()
        raise
    except SQLAlchemyError:
        raise _db_unavailable(request, "appointment write", db)

    _APPOINTMENT_STORE.append(stored)
    return stored


@router.get("/appointments", response_model=List[HealthcareAppointment])
def list_appointments(
    request: Request,
    limit: int = _limit_param(),
    offset: ListOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists clinical appointments, ordered by start time and paginated (limit/offset).

    A clinician or admin sees every appointment; anyone else only appointments
    of patients they own (an empty list if they own none).
    """
    try:
        query = db.query(HealthcareAppointmentModel)
        if not is_privileged(current_user, CLINICAL_ROLES):
            query = query.filter(HealthcareAppointmentModel.patient_id.in_(_owned_patient_ids(current_user)))
        appointments = (
            query.order_by(HealthcareAppointmentModel.start_at.asc().nulls_last(), HealthcareAppointmentModel.id)
            .offset(offset)
            .limit(limit)
            .all()
        )
    except SQLAlchemyError:
        raise _db_unavailable(request, "appointment list", db)
    return [_appointment_resource(a) for a in appointments]


@router.post("/dosage/calculate", response_model=PediatricDosageResponse)
async def calculate_pediatric_dosage(
    request: PediatricDosageRequest,
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> PediatricDosageResponse:
    """
    Calculates pediatric clinical medication dosage based on patient weight (kg).
    patient_id may be at most 64 characters and drug_name at most 200 (422 otherwise).
    Supports defect simulation:
    - CLINICAL_DOSAGE_ROUNDING_ERROR: Injects arithmetic floor truncation defect.
    """
    for field_name, max_length in DOSAGE_TEXT_CAPS.items():
        if len(getattr(request, field_name)) > max_length:
            raise unprocessable(
                f"{field_name} must be at most {max_length} characters.",
                loc=("body", field_name),
                error_type="string_too_long",
            )
    is_rounding_defect = resolve_defect(x_simulate_defect) is HealthcareDefectType.CLINICAL_DOSAGE_ROUNDING_ERROR
    res = ClinicalDosageCalculator.calculate(
        weight_kg=request.patient_weight_kg,
        mg_per_kg=request.recommended_mg_per_kg,
        frequency_hours=request.frequency_hours,
        simulate_rounding_defect=is_rounding_defect,
    )
    require_finite(
        (res["single_dose_mg"], res["daily_total_mg"]),
        "Dosage is too large to calculate; check recommended_mg_per_kg.",
    )
    warning = res.get("warning")
    if request.patient_weight_kg * request.recommended_mg_per_kg > 2000.0 or is_rounding_defect:
        warning = warning or "WARNING: Dose exceeds maximum safe pediatric threshold (exceeds max recommended limits)"

    return PediatricDosageResponse(
        patient_id=request.patient_id,
        drug_name=request.drug_name,
        patient_weight_kg=res["patient_weight_kg"],
        recommended_mg_per_kg=res["recommended_mg_per_kg"],
        single_dose_mg=res["single_dose_mg"],
        daily_total_mg=res["daily_total_mg"],
        frequency_hours=res["frequency_hours"],
        precision_verified=res["precision_verified"],
        warning=warning,
    )


@router.get("/defects", response_model=List[DefectSummary])
async def list_healthcare_defects() -> List[Dict[str, Any]]:
    """Returns documentation and simulation instructions for Healthcare defect scenarios."""
    return defect_catalog(HEALTHCARE_DEFECT_REGISTRY, include_code=False)
