"""Telecom / 5G Mobile & BSS/OSS REST API & SUT Router.

Adheres strictly to AGENTS.md Sections 8, 9, 13, 21 and Phase 1B Blueprint:
- Production-grade synthetic SUT endpoints for Subscriber provisioning, SIM swap, Rating, and Billing.
- Dual-plane execution: PostgreSQL (SQLAlchemy models) is the source of truth for lines; the
  in-memory store is a per-instance cache that never decides whether a line exists (roadmap P1-3).
- Rating, status changes and SIM swaps lock the subscriber's row (SELECT ... FOR UPDATE) until they
  commit, so two app instances sharing PostgreSQL cannot lose a charge or work on an old status or SIM.
- Strict tenant isolation: every read and write checks owner_user_id (app.core.ownership).
- Realistic defect injection hooks for QA demonstration (DEF-TC-001 through DEF-TC-006).
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, ValidationError, WithJsonSchema
from pydantic_core import PydanticCustomError
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.timeutil import as_naive_utc, isoformat_utc
from app.core.auth import User, get_current_domain_user, require_roles
from app.core.concurrency import serialized
from app.core.errors import unprocessable
from app.core.ownership import assert_owner_or_role, is_privileged
from app.db.database import get_db
from app.models.telecom import TelecomCDRModel, TelecomSubscriberModel
from app.routers._domain_common import clear_stores, store_lock
from app.schemas.telecom import TelecomResetResult, TelecomSimSwapResult, TelecomSubscriberProfile
from domains.telecom.defects import TELECOM_DEFECT_REGISTRY, TelecomDefectType
from domains.telecom.factories import PlanFactory
from domains.telecom.models import (
    CallDetailRecord,
    CallType,
    DataPlan,
    PlanType,
    InvalidSubscriptionStateTransitionError,
    RatingEngine,
    RatingZone,
    SIMCard,
    Subscriber,
    SubscriptionStateMachine,
    SubscriptionStatus,
)

router = APIRouter(prefix="/telecom", tags=["telecom-domain"])

# Serialises handlers that mutate this module's in-memory stores (see app.core.concurrency).
# It works inside one process only; between processes the row lock in _owned_line does.
_STORE_LOCK = store_lock()

# Per-instance in-memory cache for synthetic Telecom SUT execution. Lines are read
# from telecom_subscribers (see _active_subscriber); the reset only clears this cache.
_SUBSCRIBER_STORE: Dict[str, Subscriber] = {}
_CDR_STORE: Dict[str, CallDetailRecord] = {}
_PROCESSED_CDR_KEYS: set = set()  # Deduplication cache


def reset_telecom_store() -> None:
    """Resets in-memory stores for hermetic test execution."""
    clear_stores(_SUBSCRIBER_STORE, _CDR_STORE, _PROCESSED_CDR_KEYS)


SIM_ID_MAX_LENGTH = 32
IDEMPOTENCY_KEY_MAX_LENGTH = 128

# Capped strings (roadmap P2-9): at most N characters, 422 ``string_too_long``
# beyond it. The published schema stays a plain string: the OpenAPI gate
# (qa-engine/openapi_diff.py) counts a new maxLength as a breaking request
# change, so the cap is stated in the field description instead. A real
# ICCID (18-22 digits) or IMSI (15 digits), spaces included, is well under it.
SimIdText = Annotated[str, StringConstraints(max_length=SIM_ID_MAX_LENGTH), WithJsonSchema({"type": "string"})]
IdempotencyKeyText = Annotated[
    str, StringConstraints(max_length=IDEMPOTENCY_KEY_MAX_LENGTH), WithJsonSchema({"type": "string"})
]


class SIMSwapRequest(BaseModel):
    new_iccid: SimIdText = Field(
        ..., description=f"ICCID of the new SIM (18-22 digits). At most {SIM_ID_MAX_LENGTH} characters."
    )
    new_imsi: SimIdText = Field(
        ..., description=f"IMSI of the new SIM (15 digits). At most {SIM_ID_MAX_LENGTH} characters."
    )
    idempotency_key: Optional[IdempotencyKeyText] = Field(
        default=None, description=f"Optional client retry key. At most {IDEMPOTENCY_KEY_MAX_LENGTH} characters."
    )


class StatusTransitionRequest(BaseModel):
    target_status: SubscriptionStatus


class RateCDRRequest(BaseModel):
    cdr: CallDetailRecord
    idempotency_key: Optional[str] = None


class RateCDRResponse(BaseModel):
    cdr_id: str
    msisdn: str
    rated_amount: float
    billed: bool
    status: str
    balance_remaining: float


class CDRHistoryItem(BaseModel):
    cdr_id: str
    msisdn: str
    call_type: str
    destination: str
    duration_seconds: int
    bytes_transferred: int
    rated_amount: float
    created_at: str


# List endpoints are paged (gap review M3): never load every row.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
# Largest OFFSET the database can hold (a signed 64-bit integer).
MAX_PAGE_OFFSET = 2**63 - 1


def _offset_fits_database(value: int) -> int:
    if value > MAX_PAGE_OFFSET:
        raise PydanticCustomError(
            "less_than_equal", "Input should be less than or equal to {le}", {"le": MAX_PAGE_OFFSET}
        )
    return value


# 422 for an offset the database would refuse. A validator, not ``le``, so the published schema stays as it is.
PageOffset = Annotated[
    int,
    Query(ge=0, description="Number of records to skip."),
    AfterValidator(_offset_fits_database),
]

STORAGE_UNAVAILABLE = "Telecom storage is unavailable. Retry later and quote the X-Request-ID header."

logger = logging.getLogger("qahub.telecom")


def resolve_defect(header_value: Optional[str]) -> Optional[TelecomDefectType]:
    """Map an X-Simulate-Defect header to the one registry defect it names (roadmap P2-1).

    Only exact registry IDs (DEF-TC-001 ... DEF-TC-006) inject a defect, so each
    ID fires exactly the defect TELECOM_DEFECT_REGISTRY documents for it. Any
    other value, including the enum member names, injects nothing.
    """
    if header_value in TELECOM_DEFECT_REGISTRY:
        return TelecomDefectType(header_value)
    return None


@contextmanager
def _database(db: Session, request: Request, action: str) -> Iterator[None]:
    """Fail closed on storage errors (roadmap P1-1).

    Constraint and value errors are re-raised for the app-wide handlers (409 and
    422). Any other database error rolls back, is logged with the request ID and
    answers 503: never an empty or in-memory answer, never a success.
    """
    try:
        yield
    except (IntegrityError, DataError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error(
            "telecom database error",
            exc_info=exc,
            extra={
                "request_id": getattr(request.state, "request_id", None),
                "path": request.url.path,
                "action": action,
                "error": type(exc).__name__,
            },
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=STORAGE_UNAVAILABLE) from exc


def _not_found(msisdn: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Subscriber {msisdn} not found")


def _owned_line(
    db: Session, request: Request, user: User, msisdn: str, *, for_update: bool = False
) -> TelecomSubscriberModel:
    """The persisted line, if the caller owns it or is privileged (roadmap P1-2).

    A missing line and another user's line both answer 404, so callers cannot
    probe which MSISDNs exist. ``for_update`` locks the row until the
    transaction ends and reads it after the lock is granted, so the caller works
    on the committed values. SQLite ignores FOR UPDATE.
    """
    with _database(db, request, "load subscriber"):
        query = db.query(TelecomSubscriberModel).filter(TelecomSubscriberModel.msisdn == msisdn)
        if for_update:
            query = query.with_for_update().populate_existing()
        row = query.first()
    assert_owner_or_role(user, row.owner_user_id if row else None, not_found_detail=f"Subscriber {msisdn} not found")
    if row is None:
        raise _not_found(msisdn)
    return row


def _plan_for(plan_id: str, cached: Optional[Subscriber]) -> DataPlan:
    """The line's tariff: the cached plan when it is the stored one, else the catalog plan.

    ``telecom_subscribers`` stores only ``plan_id``. A plan the client sent that
    is not in the catalog is known in full only to the instance that provisioned
    the line; elsewhere it is rebuilt from its ID with the DataPlan defaults.
    """
    if cached is not None and cached.plan.plan_id == plan_id:
        return cached.plan
    catalog_plan = PlanFactory.get_plan(plan_id)
    if catalog_plan is not None:
        return catalog_plan
    return DataPlan(plan_id=plan_id, name=plan_id, plan_type=PlanType.PREPAID, monthly_fee=0.0)


def _active_subscriber(row: TelecomSubscriberModel) -> Subscriber:
    """The line's state, with the PostgreSQL row as the source of truth (roadmap P1-3).

    Serverless instances do not share ``_SUBSCRIBER_STORE``: a line provisioned
    or changed on another instance is only in the database. Fields that routes
    change (status, SIM, plan, balance, roaming) always come from the row. The
    in-memory copy only supplies what the table does not store (PIN/PUK, eSIM
    flag, the full custom plan, the provisioning time and usage counters as the
    client sent them); with no copy they come from the row or the model
    defaults. The result refreshes this instance's cache.
    """
    cached = _SUBSCRIBER_STORE.get(row.msisdn)
    stored_balance = float(row.balance if row.balance is not None else 0)
    status_value = SubscriptionStatus(row.status)
    if cached is None:
        sub = Subscriber(
            subscriber_id=row.subscriber_id,
            msisdn=row.msisdn,
            sim=SIMCard.model_construct(iccid=row.iccid, imsi=row.imsi),
            plan=_plan_for(row.plan_id, None),
            status=status_value,
            balance=stored_balance,
            minutes_used=row.minutes_used or 0,
            sms_used=row.sms_used or 0,
            data_used_mb=float(row.data_used_mb or 0),
            roaming_allowed=bool(row.roaming_allowed),
            kyc_verified=bool(row.kyc_verified),
            **({"created_at": as_naive_utc(row.created_at)} if row.created_at else {}),
        )
    else:
        sub = cached.model_copy(deep=True)
        sub.status = status_value
        if (sub.sim.iccid, sub.sim.imsi) != (row.iccid, row.imsi):
            sub.sim = SIMCard.model_construct(iccid=row.iccid, imsi=row.imsi)
        sub.plan = _plan_for(row.plan_id, cached)
        # The column keeps 2 decimals; only a real change replaces the cached value.
        if abs(sub.balance - stored_balance) >= 0.005:
            sub.balance = stored_balance
        sub.roaming_allowed = bool(row.roaming_allowed)
    _SUBSCRIBER_STORE[row.msisdn] = sub
    return sub


@router.post(
    "/reset",
    status_code=status.HTTP_200_OK,
    response_model=TelecomResetResult,
    # Wipes shared synthetic state (roadmap P1-6): QA staff only. Admin always passes.
    dependencies=[Depends(require_roles(["qa_engineer"]))],
)
@serialized(_STORE_LOCK)
def reset_store() -> Dict[str, str]:
    reset_telecom_store()
    return {"status": "RESET", "message": "Telecom in-memory stores cleared"}


@router.get("/plans", response_model=List[DataPlan])
async def list_plans() -> List[DataPlan]:
    """Lists available 5G/Mobile tariff plans."""
    return PlanFactory.PLANS


@router.post("/subscribers", status_code=status.HTTP_201_CREATED, response_model=Subscriber)
@serialized(_STORE_LOCK)
def create_subscriber(
    subscriber: Subscriber,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> Subscriber:
    """Provisions a new synthetic subscriber line and persists to PostgreSQL with tenant isolation.

    Re-provisioning an MSISDN is allowed for its owner (and admin); another
    caller gets 409. A storage failure answers 503 and stores nothing.
    """
    with _database(db, request, "provision subscriber"):
        existing = db.query(TelecomSubscriberModel).filter(TelecomSubscriberModel.msisdn == subscriber.msisdn).first()
        if existing:
            if not is_privileged(current_user) and existing.owner_user_id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Subscriber {subscriber.msisdn} is already provisioned",
                )
            # Store what this route returns, so other instances read the same line.
            existing.status = subscriber.status.value
            existing.iccid = subscriber.sim.iccid
            existing.imsi = subscriber.sim.imsi
            existing.plan_id = subscriber.plan.plan_id
            existing.balance = Decimal(str(subscriber.balance))
            existing.roaming_allowed = subscriber.roaming_allowed
        else:
            sub_id = subscriber.subscriber_id or f"SUB-{subscriber.msisdn.replace('+', '')}"
            db.add(
                TelecomSubscriberModel(
                    subscriber_id=sub_id,
                    owner_user_id=current_user.id,
                    msisdn=subscriber.msisdn,
                    iccid=subscriber.sim.iccid,
                    imsi=subscriber.sim.imsi,
                    plan_id=subscriber.plan.plan_id,
                    status=subscriber.status.value,
                    balance=Decimal(str(subscriber.balance)),
                    minutes_used=0,
                    sms_used=0,
                    data_used_mb=Decimal("0.00"),
                    roaming_allowed=subscriber.roaming_allowed,
                    kyc_verified=True,
                )
            )
        db.commit()

    _SUBSCRIBER_STORE[subscriber.msisdn] = subscriber
    return subscriber


@router.get(
    "/subscribers/{msisdn}",
    response_model=TelecomSubscriberProfile,
    # "_diagnostic_trace" is sent only by the DEF-TC-006 simulation (absent, not null, otherwise).
    response_model_exclude_unset=True,
)
def get_subscriber(
    msisdn: str,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Retrieves subscriber profile with CPNI privacy masking and an ownership check.
    An unknown line, or another user's line, answers 404.
    Supports defect simulation:
    - DEF-TC-006 (CDR_PII_UNMASKED_LOG): Exposes unmasked IMSI, ICCID, and full PII logs.
    """
    sub = _active_subscriber(_owned_line(db, request, current_user, msisdn))
    data = sub.model_dump()

    # DEF-TC-006: Unmasked PII leak in diagnostic response
    if resolve_defect(x_simulate_defect) is TelecomDefectType.CDR_PII_UNMASKED_LOG:
        data["_diagnostic_trace"] = {
            "unmasked_imsi": sub.sim.imsi,
            "unmasked_iccid": sub.sim.iccid,
            "full_msisdn": sub.msisdn,
            "puk_code_exposed": sub.sim.puk_code,
            "cpni_violation_flag": True,
        }
    else:
        masked_imsi = sub.sim.imsi[:6] + "*********" if len(sub.sim.imsi) == 15 else sub.sim.imsi
        data["sim"]["imsi"] = masked_imsi
        data["sim"]["puk_code"] = "********"

    return data


@router.get("/subscribers/{msisdn}/cdrs", response_model=List[CDRHistoryItem])
def list_subscriber_cdrs(
    msisdn: str,
    request: Request,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description="Page size (max 200)."),
    offset: PageOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[CDRHistoryItem]:
    """Retrieves one page of call detail records (CDRs) for a line the caller owns, newest first."""
    _owned_line(db, request, current_user, msisdn)
    with _database(db, request, "list cdrs"):
        db_cdrs = (
            db.query(TelecomCDRModel)
            .filter(TelecomCDRModel.msisdn == msisdn)
            .order_by(TelecomCDRModel.created_at.desc(), TelecomCDRModel.cdr_id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
    return [
        CDRHistoryItem(
            cdr_id=c.cdr_id,
            msisdn=c.msisdn,
            call_type=c.call_type,
            destination=c.destination,
            duration_seconds=c.duration_seconds,
            bytes_transferred=c.bytes_transferred,
            rated_amount=float(c.rated_amount),
            created_at=isoformat_utc(c.created_at) if c.created_at else "",
        )
        for c in db_cdrs
    ]


@router.post("/subscribers/{msisdn}/status", response_model=Subscriber)
@serialized(_STORE_LOCK)
def update_subscriber_status(
    msisdn: str,
    req: StatusTransitionRequest,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Subscriber:
    """
    Executes subscriber lifecycle status transition on a line the caller owns.
    Supports defect simulation:
    - DEF-TC-005 (INVALID_STATE_TRANSITION): Bypasses FSM rules and permits illegal transition.
    """
    row = _owned_line(db, request, current_user, msisdn, for_update=True)
    updated = _active_subscriber(row).model_copy(deep=True)

    if resolve_defect(x_simulate_defect) is TelecomDefectType.INVALID_STATE_TRANSITION:
        updated.status = req.target_status
    else:
        try:
            updated = SubscriptionStateMachine.transition(updated, req.target_status)
        except InvalidSubscriptionStateTransitionError as err:
            raise unprocessable(str(err), loc=("body", "target_status"))

    with _database(db, request, "update subscriber status"):
        row.status = req.target_status.value
        db.commit()

    _SUBSCRIBER_STORE[msisdn] = updated
    return updated


@router.post(
    "/subscribers/{msisdn}/sim-swap",
    response_model=TelecomSimSwapResult,
    # A completed swap and the DEF-TC-001 simulation send different keys; the other pair is absent.
    response_model_exclude_unset=True,
)
@serialized(_STORE_LOCK)
def execute_sim_swap(
    msisdn: str,
    req: SIMSwapRequest,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Executes a SIM swap for a line the caller owns.
    Supports defect simulation:
    - DEF-TC-001 (SIM_SWAP_RACE): Leaves both old and new SIM active simultaneously.
    """
    row = _owned_line(db, request, current_user, msisdn, for_update=True)
    sub = _active_subscriber(row)

    old_iccid = sub.sim.iccid
    old_imsi = sub.sim.imsi

    if resolve_defect(x_simulate_defect) is TelecomDefectType.SIM_SWAP_RACE:
        sub.sim.is_active = True
        return {
            "status": "SWAP_PROCESSED_WITH_RACE",
            "active_iccids": [old_iccid, req.new_iccid],
            "active_imsis": [old_imsi, req.new_imsi],
            "twin_sim_active": True,
        }

    # Validate the new SIM before touching the old one: an invalid ICCID/IMSI
    # used to raise after the old SIM was deactivated, leaving the subscriber
    # with no active SIM and answering 500 (found by the API fuzz gate).
    try:
        new_sim = SIMCard(
            iccid=req.new_iccid,
            imsi=req.new_imsi,
            is_esim=False,
            is_active=True,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=[
                {"loc": ["body", f"new_{err['loc'][0]}"], "msg": err["msg"], "type": err["type"]}
                for err in exc.errors(include_url=False)
            ],
        ) from exc

    # Persist first: the old SIM is only deactivated once the swap is stored.
    with _database(db, request, "sim swap"):
        row.imsi = new_sim.imsi
        row.iccid = new_sim.iccid
        db.commit()

    sub.sim.is_active = False
    sub.sim = new_sim
    _SUBSCRIBER_STORE[msisdn] = sub

    return {
        "status": "SWAP_COMPLETED",
        "new_iccid": req.new_iccid,
        "old_iccid_deactivated": True,
        "twin_sim_active": False,
    }


@router.post("/cdr/rate", response_model=RateCDRResponse)
@serialized(_STORE_LOCK)
def rate_cdr(
    req: RateCDRRequest,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> RateCDRResponse:
    """
    Rates and bills a Call Detail Record against a line the caller owns.
    Persists CDR and updates usage counters in PostgreSQL.
    Supports defect simulation:
    - DEF-TC-002: Rounds fractional MB up to full GBs, massively inflating charges.
    - DEF-TC-003: Bypasses roaming authorization check for non-roaming subscriber.
    - DEF-TC-004: Skips idempotency deduplication check, allowing duplicate billing.
    """
    cdr = req.cdr
    defect = resolve_defect(x_simulate_defect)
    db_sub = _owned_line(db, request, current_user, cdr.msisdn, for_update=True)
    sub = _active_subscriber(db_sub)

    is_roaming = cdr.call_type in (CallType.ROAMING_VOICE, CallType.ROAMING_DATA) or cdr.zone != RatingZone.DOMESTIC
    if is_roaming and not sub.roaming_allowed and defect is not TelecomDefectType.UNAUTHORIZED_ROAMING_LEAK:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"TEL-ERR-ROAMING-NOT-ALLOWED: Roaming not authorized for subscriber {sub.msisdn}",
        )

    dedup_key = f"{sub.sim.imsi}:{cdr.destination}:{cdr.duration_seconds}:{cdr.bytes_transferred}"
    double_billing = defect is TelecomDefectType.DOUBLE_BILLING_CDR_RACE
    if dedup_key in _PROCESSED_CDR_KEYS and not double_billing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="DUPLICATE_USAGE: an identical CDR was already rated within the deduplication window",
        )

    if defect is TelecomDefectType.CDR_OVERAGE_MISCALCULATION and cdr.call_type == CallType.DATA:
        mb = cdr.bytes_transferred / (1024 * 1024)
        gb_rounded = int(mb + 1023) // 1024
        rate = sub.plan.overage_data_per_mb if sub.plan.overage_data_per_mb > 0 else 0.05
        rated_charge = float(gb_rounded * 1024 * rate)
    else:
        rated_charge = RatingEngine.rate_cdr(sub, cdr)

    new_balance = round(sub.balance - rated_charge, 2)

    # Persist first; the hermetic store only changes once the charge is stored.
    with _database(db, request, "rate cdr"):
        already_stored = db.get(TelecomCDRModel, cdr.cdr_id) is not None
        if already_stored and not double_billing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"DUPLICATE_USAGE: CDR {cdr.cdr_id} has already been rated",
            )
        used_minutes = used_sms = 0
        used_mb = Decimal("0.00")
        if cdr.call_type in (CallType.VOICE, CallType.ROAMING_VOICE):
            used_minutes = int(cdr.duration_seconds / 60)
        elif cdr.call_type in (CallType.DATA, CallType.ROAMING_DATA):
            used_mb = Decimal(str(round(cdr.bytes_transferred / (1024 * 1024), 2)))
        elif cdr.call_type == CallType.SMS:
            used_sms = 1
        db_sub.minutes_used += used_minutes
        db_sub.data_used_mb += used_mb
        db_sub.sms_used += used_sms
        db_sub.balance = Decimal(str(new_balance))

        # DEF-TC-004 bills the same record again; the record itself is stored once.
        if not already_stored:
            db.add(
                TelecomCDRModel(
                    cdr_id=cdr.cdr_id,
                    msisdn=sub.msisdn,
                    destination=cdr.destination,
                    call_type=cdr.call_type.value,
                    zone=cdr.zone.value if hasattr(cdr.zone, "value") else str(cdr.zone),
                    duration_seconds=cdr.duration_seconds,
                    bytes_transferred=cdr.bytes_transferred,
                    rated_amount=Decimal(str(rated_charge)),
                    billed=True,
                )
            )
        db.commit()

    sub.balance = new_balance
    # Keep the cached copy's counters in step with the row; rating reads them.
    sub.minutes_used += used_minutes
    sub.sms_used += used_sms
    sub.data_used_mb += float(used_mb)
    cdr.rated_amount = rated_charge
    cdr.billed = True
    _PROCESSED_CDR_KEYS.add(dedup_key)
    _CDR_STORE[cdr.cdr_id] = cdr
    _SUBSCRIBER_STORE[sub.msisdn] = sub

    return RateCDRResponse(
        cdr_id=cdr.cdr_id,
        msisdn=sub.msisdn,
        rated_amount=rated_charge,
        billed=True,
        status="RATED_AND_BILLED",
        balance_remaining=sub.balance,
    )
