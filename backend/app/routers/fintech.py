"""FinTech & Digital Banking REST API & SUT Router.

Adheres strictly to AGENTS.md Sections 8, 9, 13, 21 and Phase 1B Blueprint:
- Production-grade synthetic SUT endpoints for Bank Accounts, Double-Entry Transfers, ISO 20022 SWIFT, KYC/AML, and Fraud Detection.
- The database (PostgreSQL in deployments) is the only store for accounts and
  transactions. A database failure answers 503; it never falls back to other
  customers' data (roadmap P1-1).
- Every account read and write checks ownership with app.core.ownership: a
  record the caller does not own answers 404, exactly like a missing one (P1-2).
- Transfers lock both accounts (SELECT ... FOR UPDATE, in account-id order) and
  use Decimal amounts, so concurrent transfers cannot overdraw or create money (P1-3).
- The KYC tier limit is a daily one: it counts what the source account has sent
  since 00:00 UTC, in units of the account's own currency. Both accounts of a
  transfer must be active and hold the same currency; nothing is converted.
- Realistic defect injection hooks for QA demonstration (DEF-FT-001 through DEF-FT-006).
  resolve_defect() maps the X-Simulate-Defect header to exactly one registry
  defect, so each code fires the defect GET /fintech/defects documents for it
  (roadmap P2-1).
"""

import logging
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.timeutil import isoformat_utc, isoformat_utc_z, utc_now
from app.core.auth import User, get_current_domain_user, require_roles
from app.core.errors import require_finite, unprocessable
from app.core.ownership import assert_owner_or_role, is_privileged
from app.db.database import get_db
from app.models.fintech import FinTechAccountModel, FinTechTransactionModel
from app.routers._domain_common import defect_catalog, resolve_registry_defect
from app.schemas.fintech import (
    FinTechDefectSummary,
    FinTechSwiftReceipt,
    FinTechTransaction,
    FinTechTransferReceipt,
)
from domains.fintech.defects import FINTECH_DEFECT_REGISTRY, FinTechDefectType
from domains.fintech.factories import FXCalculator
from domains.fintech.models import (
    AccountType,
    BankAccount,
    Currency,
    FraudEvaluationRequest,
    FraudEvaluationResponse,
    FXExchangeRequest,
    FXExchangeResponse,
    ISO20022CreditTransfer,
    KYCTier,
    KYCVerificationRequest,
    KYCVerificationResponse,
)

router = APIRouter(prefix="/fintech", tags=["fintech-domain"])
logger = logging.getLogger("qahub.fintech")

# Pagination for list endpoints (gap review M3).
LIST_DEFAULT_LIMIT = 50
LIST_MAX_LIMIT = 200
# Largest OFFSET the database can hold (a signed 64-bit integer).
LIST_MAX_OFFSET = 2**63 - 1


def _offset_fits_database(value: int) -> int:
    if value > LIST_MAX_OFFSET:
        raise PydanticCustomError(
            "less_than_equal", "Input should be less than or equal to {le}", {"le": LIST_MAX_OFFSET}
        )
    return value


# 422 for an offset the database would refuse. A validator, not ``le``, so the published schema stays as it is.
ListOffset = Annotated[int, Query(ge=0), AfterValidator(_offset_fits_database)]


def resolve_defect(header_value: Optional[str]) -> Optional[FinTechDefectType]:
    """Map an X-Simulate-Defect header to the one FinTech registry defect it names (roadmap P2-1).

    Accepts a FINTECH_DEFECT_REGISTRY key (``KYC_TIER_LIMIT_BYPASS``) or that
    entry's own code (``DEF-FT-003``). Anything else, including retired aliases
    such as ``IDOR_STATEMENT_LEAK`` and other domains' codes, injects nothing.
    """
    return resolve_registry_defect(header_value, FINTECH_DEFECT_REGISTRY, FinTechDefectType)


DB_UNAVAILABLE_DETAIL = (
    "The FinTech data store is unavailable. Nothing was changed; retry later and quote the request ID if it persists."
)
INVALID_TRANSFER_MSG = "Invalid transfer parameters: source, destination, and positive amount required."

# Daily transfer limit per KYC tier, in units of the account's own currency; None means no limit.
_KYC_TIER_LIMITS: Dict[str, Optional[Decimal]] = {
    KYCTier.TIER_1_BASIC.value: Decimal("1000.00"),
    KYCTier.TIER_2_VERIFIED.value: Decimal("25000.00"),
    KYCTier.TIER_3_ENHANCED.value: None,
}
_DEFAULT_KYC_LIMIT = Decimal("1000.00")


class TransferRequest(BaseModel):
    """Body of POST /fintech/transfers.

    Fields are optional at the schema level so that a missing field gets the
    same 422 message as a non-positive amount. ``amount`` is a Decimal with at
    most 2 decimal places and 12 whole digits (the ledger's NUMERIC(14, 2)), so
    a malformed, NaN, infinite or oversized amount answers 422.
    """

    model_config = ConfigDict(extra="ignore")

    source_account_id: Optional[str] = Field(default=None, max_length=32)
    destination_account_id: Optional[str] = Field(default=None, max_length=32)
    amount: Optional[Decimal] = Field(
        default=None,
        max_digits=14,
        decimal_places=2,
        allow_inf_nan=False,
        description="Positive amount in the source account's currency.",
    )
    currency: Optional[str] = Field(
        default=None, max_length=3, description="Optional. If sent, it must be the source account's currency."
    )
    reference: Optional[str] = Field(default=None, max_length=64)


def _db_unavailable(db: Session, request: Request, action: str, exc: SQLAlchemyError) -> HTTPException:
    """Roll back, log the failure with the request ID and return a 503 to raise."""
    try:
        db.rollback()
    except SQLAlchemyError:  # the connection may already be gone
        logger.warning("FinTech rollback after a database error also failed")
    logger.error(
        "FinTech %s failed: database error",
        action,
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={
            "request_id": getattr(request.state, "request_id", None),
            "path": request.url.path,
            "error": type(exc).__name__,
        },
    )
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DB_UNAVAILABLE_DETAIL)


def _enum_or(enum_cls, value: str, default):
    try:
        return enum_cls(value)
    except ValueError:
        return default


def _to_bank_account(row: FinTechAccountModel) -> BankAccount:
    return BankAccount(
        account_id=row.account_id,
        account_holder=row.account_holder,
        email=row.email,
        iban=row.iban,
        bic_swift=row.bic_swift,
        currency=Currency(row.currency),
        balance=float(row.balance),
        account_type=_enum_or(AccountType, row.account_type, AccountType.CHECKING),
        kyc_tier=_enum_or(KYCTier, row.kyc_tier, KYCTier.TIER_1_BASIC),
        is_active=row.is_active,
    )


@router.post("/accounts", status_code=status.HTTP_201_CREATED, response_model=BankAccount)
def create_account(
    account: BankAccount,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> BankAccount:
    """Creates a bank account owned by the caller. An existing account ID or IBAN answers 409."""
    try:
        if db.get(FinTechAccountModel, account.account_id) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bank account '{account.account_id}' already exists.",
            )
        row = FinTechAccountModel(
            account_id=account.account_id,
            owner_user_id=current_user.id,
            iban=account.iban,
            bic_swift=account.bic_swift,
            account_holder=account.account_holder,
            email=account.email,
            account_type=account.account_type.value,
            currency=account.currency.value,
            balance=Decimal(str(account.balance)),
            kyc_tier=account.kyc_tier.value,
            is_active=account.is_active,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _to_bank_account(row)
    except (DataError, IntegrityError):
        # A duplicate IBAN or a value the column cannot hold: the global
        # handlers answer 409 / 422. Nothing was stored.
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        raise _db_unavailable(db, request, "account creation", exc) from exc


@router.get("/accounts", response_model=List[BankAccount])
def list_accounts(
    request: Request,
    limit: int = Query(default=LIST_DEFAULT_LIMIT, ge=1, le=LIST_MAX_LIMIT),
    offset: ListOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[BankAccount]:
    """Lists the caller's accounts, newest first (admin and staff see all). No accounts gives []."""
    stmt = select(FinTechAccountModel)
    if not is_privileged(current_user):
        stmt = stmt.where(FinTechAccountModel.owner_user_id == current_user.id)
    stmt = (
        stmt.order_by(FinTechAccountModel.created_at.desc(), FinTechAccountModel.account_id).limit(limit).offset(offset)
    )
    try:
        rows = db.execute(stmt).scalars().all()
    except SQLAlchemyError as exc:
        raise _db_unavailable(db, request, "account listing", exc) from exc
    return [_to_bank_account(row) for row in rows]


@router.get("/accounts/{account_id}", response_model=BankAccount)
def get_account(
    account_id: str,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_user_role: Optional[str] = Header(default="account_owner", alias="X-User-Role"),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> BankAccount:
    """
    Retrieves account details and available balance. Another customer's account answers 404.
    Supports defect simulation:
    - IDOR_ACCOUNT_STATEMENT_ACCESS: Bypasses account authorization checks.
    """
    is_idor_defect = resolve_defect(x_simulate_defect) is FinTechDefectType.IDOR_ACCOUNT_STATEMENT_ACCESS
    not_found = f"Bank account '{account_id}' not found."
    if not is_idor_defect:
        effective_role = current_user.role if current_user.role != "passenger" else x_user_role
        if effective_role in ["unauthorized", "guest", "foreign_user"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: User not authorized to view requested bank account statement.",
            )

    try:
        row = db.get(FinTechAccountModel, account_id)
    except SQLAlchemyError as exc:
        raise _db_unavailable(db, request, "account lookup", exc) from exc

    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found)
    if not is_idor_defect:
        assert_owner_or_role(current_user, row.owner_user_id, not_found_detail=not_found)
    return _to_bank_account(row)


@router.get("/transactions/{account_id}", response_model=List[FinTechTransaction])
def list_transactions_for_account(
    account_id: str,
    request: Request,
    limit: int = Query(default=LIST_DEFAULT_LIMIT, ge=1, le=LIST_MAX_LIMIT),
    offset: ListOffset = 0,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Transaction history of one account, newest first. Another customer's or a missing account answers 404."""
    try:
        row = db.get(FinTechAccountModel, account_id)
        assert_owner_or_role(
            current_user,
            row.owner_user_id if row is not None else None,
            not_found_detail=f"Bank account '{account_id}' not found.",
        )
        if row is None:  # admin/staff asking for an unknown account
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Bank account '{account_id}' not found.")
        txns = (
            db.execute(
                select(FinTechTransactionModel)
                .where(
                    or_(
                        FinTechTransactionModel.source_account_id == account_id,
                        FinTechTransactionModel.destination_account_id == account_id,
                    )
                )
                .order_by(FinTechTransactionModel.created_at.desc(), FinTechTransactionModel.transaction_id)
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
    except SQLAlchemyError as exc:
        raise _db_unavailable(db, request, "transaction listing", exc) from exc

    return [
        {
            "transaction_id": t.transaction_id,
            "source_account_id": t.source_account_id,
            "destination_account_id": t.destination_account_id,
            "amount": float(t.amount),
            "currency": t.currency,
            "description": t.description,
            "status": t.status,
            "created_at": isoformat_utc(t.created_at) if t.created_at else "",
        }
        for t in txns
    ]


def _lock_accounts(db: Session, account_ids: List[str]) -> Dict[str, FinTechAccountModel]:
    """Locks the accounts one by one in account-id order (SELECT ... FOR UPDATE).

    A fixed order means two transfers between the same pair of accounts, in
    either direction, can never deadlock. ``populate_existing`` re-reads the
    row after the lock is granted, so the balance is the committed one.
    SQLite ignores FOR UPDATE; its single writer serialises transfers instead.
    """
    locked: Dict[str, FinTechAccountModel] = {}
    for account_id in sorted(set(account_ids)):
        row = db.execute(
            select(FinTechAccountModel)
            .where(FinTechAccountModel.account_id == account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if row is not None:
            locked[account_id] = row
    return locked


def _sent_today(db: Session, account_id: str, now: datetime) -> Decimal:
    """What the account has sent since 00:00 UTC. Call it only while holding the account's row lock,
    so that every earlier transfer from the account is committed and counted."""
    midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    total = db.execute(
        select(func.sum(FinTechTransactionModel.amount)).where(
            FinTechTransactionModel.source_account_id == account_id,
            FinTechTransactionModel.created_at >= midnight,
            FinTechTransactionModel.status == "SETTLED",
        )
    ).scalar_one()
    return Decimal(total or 0)


def _check_accounts_can_trade(
    source: FinTechAccountModel, dest: FinTechAccountModel, stated_currency: Optional[str]
) -> None:
    """422 unless both accounts are active and hold one currency, the stated one if the client sent it."""
    for account, field in ((source, "source_account_id"), (dest, "destination_account_id")):
        if not account.is_active:
            raise unprocessable(f"Account '{account.account_id}' is inactive.", loc=("body", field))
    if stated_currency and stated_currency.upper() != source.currency:
        raise unprocessable(
            f"The source account holds {source.currency}, not {stated_currency}.", loc=("body", "currency")
        )
    if dest.currency != source.currency:
        raise unprocessable(
            f"The accounts hold different currencies ({source.currency} and {dest.currency}). "
            "A transfer does not convert money.",
            loc=("body", "destination_account_id"),
        )


@router.post(
    "/transfers",
    status_code=status.HTTP_201_CREATED,
    response_model=FinTechTransferReceipt,
    # The DEF-FT-001 simulation adds two keys; a real transfer does not send them (absent, not null).
    response_model_exclude_unset=True,
)
def execute_transfer(
    payload: TransferRequest,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Executes an atomic double-entry fund transfer between two accounts.
    The caller must own the source account (admin and staff may move any);
    the database is the only ledger and both accounts are locked while it changes.
    Both accounts must be active and hold the same currency (422 otherwise).
    The KYC tier limit is daily: the source account's settled transfers since
    00:00 UTC plus this one, in units of the account's own currency (422 above it).
    Supports defect simulation:
    - DOUBLE_DEBIT_RACE: Reports a double debit that drives the balance negative.
      Simulated only: nothing is written, because the ledger's CHECK (balance >= 0) refuses it.
    - KYC_TIER_LIMIT_BYPASS: Skips the KYC daily limit.
    """
    src_id = payload.source_account_id
    dst_id = payload.destination_account_id
    amount = payload.amount

    if not src_id or not dst_id or amount is None or amount <= 0:
        raise unprocessable(INVALID_TRANSFER_MSG)
    if src_id == dst_id:
        raise unprocessable("Source and destination accounts must be different.")

    defect = resolve_defect(x_simulate_defect)
    is_kyc_defect = defect is FinTechDefectType.KYC_TIER_LIMIT_BYPASS
    is_double_debit_defect = defect is FinTechDefectType.DOUBLE_DEBIT_RACE

    try:
        try:
            accounts = _lock_accounts(db, [src_id, dst_id])
            source = accounts.get(src_id)
            source_missing = f"Source account '{src_id}' not found."
            if source is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=source_missing)
            assert_owner_or_role(current_user, source.owner_user_id, not_found_detail=source_missing)
            dest = accounts.get(dst_id)
            if dest is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Destination account '{dst_id}' not found.",
                )
            _check_accounts_can_trade(source, dest, payload.currency)

            now = utc_now()  # after the lock: the stored time and the counted day are the same
            currency = source.currency
            max_limit = _KYC_TIER_LIMITS.get(source.kyc_tier, _DEFAULT_KYC_LIMIT)
            if not is_kyc_defect and max_limit is not None:
                sent_today = _sent_today(db, src_id, now)
                if sent_today + amount > max_limit:
                    raise unprocessable(
                        f"Transfer amount {amount:.2f} {currency} plus {sent_today:.2f} {currency} already sent today "
                        f"exceeds KYC daily limit of {max_limit:.2f} {currency} for tier '{source.kyc_tier}'.",
                        loc=("body", "amount"),
                    )

            source_balance = Decimal(source.balance)
            dest_balance = Decimal(dest.balance)
            if not is_double_debit_defect and source_balance < amount:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Insufficient funds: available balance ${source_balance:.2f} is less than "
                        f"transfer amount ${amount:.2f}."
                    ),
                )
        except HTTPException:
            db.rollback()  # release the row locks; nothing was written
            raise

        txn_id = f"TXN-{secrets.token_hex(8).upper()}"
        record = {
            "transaction_id": txn_id,
            "timestamp": isoformat_utc_z(now),
            "source_account_id": src_id,
            "destination_account_id": dst_id,
            "amount": float(amount),
            "currency": currency,
        }

        if is_double_debit_defect:
            # DEF-FT-001: report what a lost-update race would do. The ledger
            # refuses a negative balance, so the simulation is never persisted.
            db.rollback()
            return {
                **record,
                "source_new_balance": float(source_balance - amount * 2),
                "dest_new_balance": float(dest_balance + amount),
                "status": "SETTLED",
                "simulated_defect": "DEF-FT-001",
                "persisted": False,
            }

        # Relative, guarded updates: even where FOR UPDATE is not available
        # (SQLite) the debit only happens if the balance still covers it at the
        # moment of the write, so a lost update cannot overdraw or create money.
        source_new = db.execute(
            update(FinTechAccountModel)
            .where(FinTechAccountModel.account_id == src_id, FinTechAccountModel.balance >= amount)
            .values(balance=FinTechAccountModel.balance - amount)
            .returning(FinTechAccountModel.balance)
            .execution_options(synchronize_session=False)
        ).scalar_one_or_none()
        if source_new is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient funds: the balance no longer covers the transfer amount ${amount:.2f}.",
            )
        dest_new = db.execute(
            update(FinTechAccountModel)
            .where(FinTechAccountModel.account_id == dst_id)
            .values(balance=FinTechAccountModel.balance + amount)
            .returning(FinTechAccountModel.balance)
            .execution_options(synchronize_session=False)
        ).scalar_one()
        db.add(
            FinTechTransactionModel(
                transaction_id=txn_id,
                source_account_id=src_id,
                destination_account_id=dst_id,
                amount=amount,
                currency=currency,
                description=f"Transfer to {dst_id}",
                status="SETTLED",
                created_at=now,
            )
        )
        db.commit()
    except (DataError, IntegrityError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        raise _db_unavailable(db, request, "transfer", exc) from exc

    return {
        **record,
        "source_new_balance": float(source_new),
        "dest_new_balance": float(dest_new),
        "status": "SETTLED",
    }


@router.post(
    "/transfers/swift",
    status_code=status.HTTP_201_CREATED,
    response_model=FinTechSwiftReceipt,
    # The pain.001 message names IBANs, not an owned account, so there is no
    # owner to check: limited to QA staff (roadmap P1-6). Admin always passes.
    dependencies=[Depends(require_roles(["qa_engineer"]))],
)
async def submit_swift_pain001(transfer: ISO20022CreditTransfer) -> Dict[str, Any]:
    """Processes an ISO 20022 pain.001 Credit Transfer Initiation message."""
    if len(transfer.debtor_iban) < 15 or len(transfer.creditor_iban) < 15:
        raise unprocessable("ISO 20022 validation error: IBAN must contain at least 15 alphanumeric characters.")

    return {
        "message_id": transfer.message_id,
        "instruction_id": transfer.instruction_id,
        "status": "ACCEPTED_SETTLEMENT_IN_PROCESS",
        "iso_standard": "pain.001.001.09",
        "amount": transfer.instructed_amount,
        "currency": transfer.instructed_currency.value,
        "timestamp": isoformat_utc_z(utc_now()),
    }


@router.post("/kyc/verify", response_model=KYCVerificationResponse)
async def verify_kyc_applicant(request: KYCVerificationRequest) -> KYCVerificationResponse:
    """Evaluates customer identity onboarding and AML sanctions risk."""
    is_sanctioned = "sanctioned" in request.full_name.lower() or "blocked" in request.full_name.lower()

    if is_sanctioned:
        return KYCVerificationResponse(
            customer_id=request.customer_id,
            full_name=request.full_name,
            assigned_tier=KYCTier.TIER_1_BASIC,
            daily_transfer_limit=0.0,
            pep_sanctions_cleared=False,
            status="REJECTED",
            review_reason="OFAC / PEP Sanctions Watchlist Match Detected",
        )

    # Tier assignment based on income verification
    if request.monthly_income >= 5000.0:
        tier = KYCTier.TIER_2_VERIFIED
        limit = 25000.0
    else:
        tier = KYCTier.TIER_1_BASIC
        limit = 1000.0

    return KYCVerificationResponse(
        customer_id=request.customer_id,
        full_name=request.full_name,
        assigned_tier=tier,
        daily_transfer_limit=limit,
        pep_sanctions_cleared=True,
        status="APPROVED",
    )


@router.post("/fraud/evaluate", response_model=FraudEvaluationResponse)
async def evaluate_fraud_risk(
    request: FraudEvaluationRequest,
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> FraudEvaluationResponse:
    """
    Scores the risk of one transaction with fixed velocity, corridor and amount rules.
    Supports defect simulation:
    - FRAUD_VELOCITY_BYPASS: Bypasses rate-limiting and approves high velocity attacks.
    """
    is_velocity_bypass = resolve_defect(x_simulate_defect) is FinTechDefectType.FRAUD_VELOCITY_BYPASS

    anomalies: List[str] = []
    risk_score = 5.0
    action: Literal["ALLOW", "CHALLENGE_2FA", "BLOCK"] = "ALLOW"

    # Rule 1: High Velocity Burst (> 3 txns / minute)
    if request.transactions_in_last_minute > 3:
        if not is_velocity_bypass:
            anomalies.append("VELOCITY_SPIKE_EXCEEDED")
            risk_score += 75.0
            action = "CHALLENGE_2FA"

    # Rule 2: Cross-Border Geolocation Anomaly
    high_risk_corridors = [("US", "NG"), ("US", "KP"), ("US", "RU")]
    corridor = (request.origin_country, request.destination_country)
    if corridor in high_risk_corridors:
        anomalies.append("IMPOSSIBLE_TRAVEL_DISTANCE")
        risk_score += 90.0
        action = "BLOCK"

    # Rule 3: High Value AML Reporting Threshold ($10,000)
    if request.amount >= 10000.0:
        anomalies.append("BSA_AML_REPORTING_THRESHOLD")
        if action != "BLOCK":
            risk_score = max(risk_score, 60.0)
            action = "CHALLENGE_2FA"

    risk_score = min(100.0, risk_score)
    return FraudEvaluationResponse(
        account_id=request.account_id,
        risk_score=risk_score,
        action=action,
        detected_anomalies=anomalies,
    )


@router.post("/exchange/calculate", response_model=FXExchangeResponse)
async def calculate_fx_exchange(
    request: FXExchangeRequest,
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> FXExchangeResponse:
    """
    Calculates foreign exchange currency conversion.
    Supports defect simulation:
    - PRECISION_ROUNDING_DRIFT: Injects floating-point cent truncation defect.
    """
    is_rounding_defect = resolve_defect(x_simulate_defect) is FinTechDefectType.PRECISION_ROUNDING_DRIFT
    res = FXCalculator.convert(
        from_curr=request.from_currency,
        to_curr=request.to_currency,
        amount=request.amount,
        simulate_rounding_defect=is_rounding_defect,
    )
    require_finite(
        (res["fee_amount"], res["converted_amount"]),
        "Amount is too large to convert.",
    )

    return FXExchangeResponse(
        from_currency=res["from_currency"],
        to_currency=res["to_currency"],
        base_amount=res["base_amount"],
        exchange_rate=res["exchange_rate"],
        fee_percentage=res["fee_percentage"],
        fee_amount=res["fee_amount"],
        converted_amount=res["converted_amount"],
        precision_verified=res["precision_verified"],
        drift_detected=res["drift_detected"],
    )


@router.get("/defects", response_model=List[FinTechDefectSummary])
async def list_fintech_defects() -> List[Dict[str, Any]]:
    """Returns documentation and simulation instructions for FinTech defect scenarios."""
    return defect_catalog(FINTECH_DEFECT_REGISTRY)
