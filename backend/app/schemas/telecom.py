"""Response models for the Telecom router routes that had none (roadmap P2-11).

They describe exactly what the routes return today, key for key and in the
same order. Keys that only one branch of a route returns are optional and,
with ``response_model_exclude_unset=True``, absent (not null) when the route
does not send them.
"""

from datetime import datetime
from typing import Annotated, List, TypeVar, Union

from pydantic import BaseModel, Field, PlainSerializer
from pydantic.json_schema import SkipJsonSchema

from domains.telecom.models import DataPlan, SubscriptionStatus

# The route used to return model_dump() output, which FastAPI encoded with
# datetime.isoformat() ("+00:00", never "Z"); keep that exact text.
IsoDateTime = Annotated[datetime, PlainSerializer(lambda value: value.isoformat(), return_type=str, when_used="json")]

_T = TypeVar("_T")
# A key the route sends only on one branch. With response_model_exclude_unset
# it is absent, never null, so the contract must not say "or null".
Omittable = Union[_T, SkipJsonSchema[None]]


class TelecomResetResult(BaseModel):
    """POST /telecom/reset."""

    status: str
    message: str


class TelecomSimProfile(BaseModel):
    """The SIM of GET /telecom/subscribers/{msisdn}.

    ``imsi`` is masked (first 6 digits, then ``*``) and ``puk_code`` is
    ``********`` unless the DEF-TC-006 simulation is on.
    """

    iccid: str
    imsi: str
    is_esim: bool
    is_active: bool
    pin_code: str
    puk_code: str


class TelecomDiagnosticTrace(BaseModel):
    """The unmasked PII leak that only the DEF-TC-006 (CDR_PII_UNMASKED_LOG) simulation sends."""

    unmasked_imsi: str
    unmasked_iccid: str
    full_msisdn: str
    puk_code_exposed: str
    cpni_violation_flag: bool


class TelecomSubscriberProfile(BaseModel):
    """GET /telecom/subscribers/{msisdn}: the line with CPNI masking."""

    subscriber_id: str
    msisdn: str
    sim: TelecomSimProfile
    plan: DataPlan
    status: SubscriptionStatus
    balance: float
    minutes_used: int
    sms_used: int
    data_used_mb: float
    roaming_allowed: bool
    kyc_verified: bool
    created_at: IsoDateTime
    diagnostic_trace: Omittable[TelecomDiagnosticTrace] = Field(
        default=None,
        alias="_diagnostic_trace",
        description="Present only with the DEF-TC-006 simulation.",
    )


class TelecomSimSwapResult(BaseModel):
    """POST /telecom/subscribers/{msisdn}/sim-swap.

    A completed swap sends ``new_iccid`` and ``old_iccid_deactivated``; the
    DEF-TC-001 (SIM_SWAP_RACE) simulation sends ``active_iccids`` and
    ``active_imsis`` instead. The other pair is absent, not null.
    """

    status: str
    active_iccids: Omittable[List[str]] = None
    active_imsis: Omittable[List[str]] = None
    new_iccid: Omittable[str] = None
    old_iccid_deactivated: Omittable[bool] = None
    twin_sim_active: bool
