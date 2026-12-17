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


class FinTechAccountModel(Base):
    """Persistent storage for FinTech Bank Accounts."""

    __tablename__ = "fintech_accounts"
    # Mirrors migration d4e5f6a7b8c9 (unique IBAN) and a7c8d9e0f1b2 (a balance
    # can never go below zero). c8d9e0f1a2b3 dropped the plain iban index, an
    # exact duplicate of the unique constraint's index.
    __table_args__ = (
        UniqueConstraint("iban", name="fintech_accounts_iban_key"),
        CheckConstraint("balance >= 0", name="ck_fintech_accounts_balance_non_negative"),
    )

    account_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # FK to users.id (migration e6f7a8b9c0d1, gap-review S2).
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_fintech_accounts_owner_user_id_users"),
        nullable=True,
        index=True,
    )
    iban: Mapped[str] = mapped_column(String(34), nullable=False)
    bic_swift: Mapped[str] = mapped_column(String(11), nullable=False)
    account_holder: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    account_type: Mapped[str] = mapped_column(String(30), default="CHECKING")
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    kyc_tier: Mapped[str] = mapped_column(String(30), default="TIER_2_VERIFIED")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FinTechTransactionModel(Base):
    """Persistent storage for double-entry transactions."""

    __tablename__ = "fintech_transactions"
    # Migration c8d9e0f1a2b3: "account history, newest first" indexes (they
    # replace the single-column account indexes, their prefixes) and CHECKs.
    # routers/fintech.py writes only SETTLED rows; a rejected transfer is not stored.
    __table_args__ = (
        Index("ix_fintech_transactions_source_created_at", "source_account_id", text("created_at DESC")),
        Index("ix_fintech_transactions_destination_created_at", "destination_account_id", text("created_at DESC")),
        CheckConstraint("amount > 0", name="ck_fintech_transactions_amount_positive"),
        CheckConstraint("status IN ('SETTLED')", name="ck_fintech_transactions_status"),
    )

    transaction_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_account_id: Mapped[str] = mapped_column(
        ForeignKey("fintech_accounts.account_id"),
        nullable=False,
    )
    destination_account_id: Mapped[str] = mapped_column(
        ForeignKey("fintech_accounts.account_id"),
        nullable=False,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="SETTLED", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
