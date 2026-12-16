"""Users that own domain records (gap-review S2).

Every ``owner_user_id`` column (bookings, healthcare_patients,
fintech_accounts, telecom_subscribers, ecommerce_orders) is a foreign key to
``users.id`` (ON DELETE RESTRICT), so no row can name an owner that does not
exist. Sign-in itself still uses the code-defined ``DEMO_USERS`` of
app/core/auth.py; this table only mirrors them (``source='demo'``, id equal to
the demo user id). No passwords are stored here.

``source='legacy'`` rows were created by migration e6f7a8b9c0d1 for owner ids
that older rows already held but no demo user has; they keep those rows valid
without changing or deleting them.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base

USER_SOURCES = ("demo", "legacy")


class UserModel(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("source IN ('demo', 'legacy')", name="ck_users_source"),
    )

    # Not generated: the id is the demo user's id (101, 201, ...) or the legacy owner id.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # NULL for legacy rows: nothing records which role their owner had.
    role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def owner_fk_name(table: str) -> str:
    """Name of the owner_user_id -> users.id foreign key on ``table`` (same in models and migration)."""
    return f"fk_{table}_owner_user_id_users"
