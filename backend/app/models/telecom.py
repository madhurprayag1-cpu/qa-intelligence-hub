from datetime import datetime
from decimal import Decimal
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.timeutil import utc_now
from app.db.database import Base
from app.models._constraints import one_of

# Values of domains/telecom/models.py SubscriptionStatus, the only statuses the
# code writes to telecom_subscribers.status.
SUBSCRIBER_STATUSES = ("pending_activation", "active", "suspended", "barred", "cancelled", "terminated")


class TelecomSubscriberModel(Base):
    """Persistent storage for Telecom mobile subscriber lines."""

    __tablename__ = "telecom_subscribers"
    # Mirrors migration d4e5f6a7b8c9 (unique constraints). c8d9e0f1a2b3 dropped
    # the plain msisdn/iccid/imsi indexes (exact duplicates of the unique
    # constraints' indexes) and added the CHECKs. balance has no ">= 0" CHECK:
    # rating may take a subscriber below zero.
    __table_args__ = (
        UniqueConstraint("msisdn", name="telecom_subscribers_msisdn_key"),
        UniqueConstraint("iccid", name="telecom_subscribers_iccid_key"),
        UniqueConstraint("imsi", name="telecom_subscribers_imsi_key"),
        CheckConstraint(one_of("status", SUBSCRIBER_STATUSES), name="ck_telecom_subscribers_status"),
        CheckConstraint("minutes_used >= 0", name="ck_telecom_subscribers_minutes_used_non_negative"),
        CheckConstraint("sms_used >= 0", name="ck_telecom_subscribers_sms_used_non_negative"),
        CheckConstraint("data_used_mb >= 0", name="ck_telecom_subscribers_data_used_non_negative"),
    )

    subscriber_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # FK to users.id (migration e6f7a8b9c0d1, gap-review S2).
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_telecom_subscribers_owner_user_id_users"),
        nullable=True,
        index=True,
    )
    msisdn: Mapped[str] = mapped_column(String(20), nullable=False)
    iccid: Mapped[str] = mapped_column(String(24), nullable=False)
    imsi: Mapped[str] = mapped_column(String(15), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)
    balance: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    minutes_used: Mapped[int] = mapped_column(Integer, default=0)
    sms_used: Mapped[int] = mapped_column(Integer, default=0)
    data_used_mb: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    roaming_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    kyc_verified: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class TelecomCDRModel(Base):
    """Persistent storage for rated Call Detail Records."""

    __tablename__ = "telecom_cdrs"
    # Migration c8d9e0f1a2b3: "usage history, newest first" index (replaces the
    # single-column msisdn index, its prefix) and CHECKs.
    __table_args__ = (
        Index("ix_telecom_cdrs_msisdn_created_at", "msisdn", text("created_at DESC")),
        CheckConstraint("duration_seconds >= 0", name="ck_telecom_cdrs_duration_non_negative"),
        CheckConstraint("bytes_transferred >= 0", name="ck_telecom_cdrs_bytes_non_negative"),
        CheckConstraint("rated_amount >= 0", name="ck_telecom_cdrs_rated_amount_non_negative"),
    )

    cdr_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    msisdn: Mapped[str] = mapped_column(
        ForeignKey("telecom_subscribers.msisdn", ondelete="RESTRICT"),
        nullable=False,
    )
    destination: Mapped[str] = mapped_column(String(50), nullable=False)
    call_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    zone: Mapped[str] = mapped_column(String(30), default="domestic")
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    bytes_transferred: Mapped[int] = mapped_column(Integer, default=0)
    rated_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    billed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
