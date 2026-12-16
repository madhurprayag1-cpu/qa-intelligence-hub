"""Request and response models for the healthcare router.

The read models describe exactly what the routes return today.

POST /healthcare/patients, /observations and /appointments take typed,
FHIR-shaped bodies (roadmap P1-2) and echo the client's own resource back
(roadmap P2-11). Every field is optional and extra FHIR elements stay allowed,
so the handler's FHIR R4 validation still answers its own 422 messages and the
FHIR_SCHEMA_VALIDATION_FAILURE simulation can still let an invalid resource
through. Types are strict (a number stays the number the client sent), and
text, lists, extra keys and the whole body are capped (roadmap P2-9).
"""

import json
from typing import Annotated, Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, model_validator

# Input caps (roadmap P2-9). Lengths that end up in a database column match it.
ID_MAX_LENGTH = 64
REFERENCE_MAX_LENGTH = 128
CODE_MAX_LENGTH = 50
SHORT_TEXT_MAX_LENGTH = 30
TEXT_MAX_LENGTH = 255
LONG_TEXT_MAX_LENGTH = 1000
NAME_PART_MAX_LENGTH = 100
DATE_TIME_MAX_LENGTH = 50
SSN_MAX_LENGTH = 32
GIVEN_NAMES_MAX_ITEMS = 10
LIST_MAX_ITEMS = 20
EXTRA_KEYS_MAX = 32
BODY_MAX_BYTES = 32 * 1024

Number = Union[StrictInt, StrictFloat]


def _text(max_length: int = TEXT_MAX_LENGTH, description: Optional[str] = None) -> Any:
    return Field(default=None, max_length=max_length, description=description)


def _items(max_items: int = LIST_MAX_ITEMS, description: Optional[str] = None) -> Any:
    return Field(default=None, max_length=max_items, description=description)


class _FhirElement(BaseModel):
    """A FHIR element: the listed keys are typed, any other FHIR key is kept as sent."""

    model_config = ConfigDict(extra="allow")


class _FhirRequestBody(_FhirElement):
    """Caps that apply to a whole request body: its JSON size and its number of extra keys."""

    @model_validator(mode="before")
    @classmethod
    def _cap_body(cls, data: Any) -> Any:
        if isinstance(data, dict):
            size = len(json.dumps(data, default=str, separators=(",", ":")).encode("utf-8"))
            if size > BODY_MAX_BYTES:
                raise ValueError(f"Request body is {size} bytes; the limit is {BODY_MAX_BYTES} bytes.")
            extra = [key for key in data if key not in cls.model_fields]
            if len(extra) > EXTRA_KEYS_MAX:
                raise ValueError(
                    f"Request body has {len(extra)} keys that are not listed in the schema; "
                    f"the limit is {EXTRA_KEYS_MAX}."
                )
        return data


class HealthcareHumanNameInput(_FhirElement):
    use: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)
    family: Optional[str] = _text(NAME_PART_MAX_LENGTH, "Family (last) name")
    given: Optional[List[Annotated[str, Field(max_length=NAME_PART_MAX_LENGTH)]]] = _items(
        GIVEN_NAMES_MAX_ITEMS, "Given (first and middle) names"
    )
    text: Optional[str] = _text()


class HealthcareContactPointInput(_FhirElement):
    system: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH, "phone, email, sms, fax, pager, url or other")
    value: Optional[str] = _text(description="Phone numbers are stored and returned masked (***-***-NNNN).")
    use: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)


class HealthcareReferenceInput(_FhirElement):
    reference: Optional[str] = _text(REFERENCE_MAX_LENGTH, "e.g. Patient/MRN-HC-100000")
    display: Optional[str] = _text()


class HealthcareCodingInput(_FhirElement):
    system: Optional[str] = _text()
    code: Optional[str] = _text(CODE_MAX_LENGTH)
    display: Optional[str] = _text()


class HealthcareCodeableConceptInput(_FhirElement):
    coding: Optional[List[HealthcareCodingInput]] = _items()
    text: Optional[str] = _text()


class HealthcareQuantityInput(_FhirElement):
    value: Optional[Number] = None
    unit: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)
    system: Optional[str] = _text()
    code: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)


class HealthcareAppointmentParticipantInput(_FhirElement):
    actor: Optional[HealthcareReferenceInput] = None
    required: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)
    status: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)


class _PatientFields(_FhirElement):
    resourceType: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH, "Patient")
    id: Optional[str] = _text(ID_MAX_LENGTH, "MRN; the server makes a random MRN-HC-... when it is left out")
    active: Optional[StrictBool] = None
    identifier: Optional[List[Dict[str, Any]]] = _items()
    name: Optional[List[HealthcareHumanNameInput]] = _items()
    telecom: Optional[List[HealthcareContactPointInput]] = _items()
    gender: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH, "male, female, other or unknown")
    birthDate: Optional[str] = _text(DATE_TIME_MAX_LENGTH, "YYYY-MM-DD")
    dob: Optional[str] = _text(DATE_TIME_MAX_LENGTH, "Deprecated alias of birthDate")
    address: Optional[List[Dict[str, Any]]] = _items()
    ssn_masked: Optional[str] = _text(SSN_MAX_LENGTH, "Masked SSN (***-**-NNNN)")


class HealthcarePatientInput(_PatientFields, _FhirRequestBody):
    """POST /healthcare/patients body: a FHIR R4 Patient.

    ``ssn_raw`` is masked to its last four digits and never stored or returned.
    """

    ssn_raw: Optional[str] = _text(SSN_MAX_LENGTH, "Raw SSN; only the masked form is stored")


class HealthcarePatientRecord(_PatientFields):
    """POST /healthcare/patients response: the Patient as sent, with ``id`` set,
    ``ssn_raw`` removed, phone numbers masked and ``ssn_masked`` / ``phone_masked`` added."""

    id: str
    ssn_masked: str
    phone_masked: str


class _ObservationFields(_FhirElement):
    resourceType: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH, "Observation")
    id: Optional[str] = _text(ID_MAX_LENGTH, "The server makes a random OBS-... when it is left out")
    status: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)
    category: Optional[List[Dict[str, Any]]] = _items()
    code: Optional[HealthcareCodeableConceptInput] = None
    subject: Optional[HealthcareReferenceInput] = None
    patient_id: Optional[str] = _text(ID_MAX_LENGTH, "Deprecated alternative to subject.reference")
    effectiveDateTime: Optional[str] = _text(DATE_TIME_MAX_LENGTH, "ISO 8601 date-time")
    valueQuantity: Optional[HealthcareQuantityInput] = None
    component: Optional[List[Dict[str, Any]]] = _items()
    interpretation: Optional[List[Dict[str, Any]]] = _items()


class HealthcareObservationInput(_ObservationFields, _FhirRequestBody):
    """POST /healthcare/observations body: a FHIR R4 Observation."""


class HealthcareObservationRecord(_ObservationFields):
    """POST /healthcare/observations response: the Observation as sent, with ``id`` set
    (and an empty ``valueQuantity.code`` filled from its unit)."""

    id: str


class _AppointmentFields(_FhirElement):
    resourceType: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH, "Appointment")
    id: Optional[str] = _text(ID_MAX_LENGTH, "The server makes a random APPT-HC-... when it is left out")
    status: Optional[str] = _text(SHORT_TEXT_MAX_LENGTH)
    serviceType: Optional[List[Dict[str, Any]]] = _items()
    start: Optional[str] = _text(DATE_TIME_MAX_LENGTH, "ISO 8601 date-time")
    end: Optional[str] = _text(DATE_TIME_MAX_LENGTH, "ISO 8601 date-time")
    participant: Optional[List[HealthcareAppointmentParticipantInput]] = _items()
    description: Optional[str] = _text(LONG_TEXT_MAX_LENGTH)


class HealthcareAppointmentInput(_AppointmentFields, _FhirRequestBody):
    """POST /healthcare/appointments body: a FHIR R4 Appointment."""


class HealthcareAppointmentRecord(_AppointmentFields):
    """POST /healthcare/appointments response: the Appointment as sent, with ``id`` set."""

    id: str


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
