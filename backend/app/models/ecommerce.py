from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.timeutil import utc_now
from app.db.database import Base
from app.models._constraints import one_of

# Status values the code writes. They mirror domains/ecommerce/models.py
# (OrderStatus, ReturnStatus); "DISBURSED" is written by POST /ecommerce/refunds
# (routers/ecommerce.py) but is not a ReturnStatus member.
ORDER_STATUSES = (
    "PENDING",
    "PAYMENT_AUTHORIZED",
    "PROCESSING",
    "SHIPPED",
    "DELIVERED",
    "CANCELLED",
    "RETURN_REQUESTED",
    "RETURNED",
)
RETURN_STATUSES = ("REQUESTED", "ITEM_INSPECTED", "REFUND_PROCESSED", "REJECTED", "DISBURSED")


class EcomProductModel(Base):
    """Persistent storage for E-Commerce Product Catalog."""

    __tablename__ = "ecommerce_products"
    # CHECKs from migrations c8d9e0f1a2b3 and e5f6a7b8c9d0 (NOT VALID on
    # PostgreSQL). The OVERSELLING_RACE demo defect no longer writes negative
    # stock: routers/ecommerce.py shows it in the API only.
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_ecommerce_products_price_non_negative"),
        CheckConstraint("weight_kg >= 0", name="ck_ecommerce_products_weight_non_negative"),
        CheckConstraint("stock_quantity >= 0", name="ck_ecommerce_products_stock_non_negative"),
    )

    sku: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    stock_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.50"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class EcomOrderModel(Base):
    """Persistent storage for E-Commerce Orders."""

    __tablename__ = "ecommerce_orders"
    # Migration c8d9e0f1a2b3: "my orders, newest first" index (replaces the
    # single-column owner_user_id index, its prefix) and CHECKs.
    __table_args__ = (
        Index("ix_ecommerce_orders_owner_user_id_created_at", "owner_user_id", text("created_at DESC")),
        CheckConstraint("subtotal >= 0", name="ck_ecommerce_orders_subtotal_non_negative"),
        CheckConstraint("discount_amount >= 0", name="ck_ecommerce_orders_discount_non_negative"),
        CheckConstraint("shipping_cost >= 0", name="ck_ecommerce_orders_shipping_non_negative"),
        CheckConstraint("tax_amount >= 0", name="ck_ecommerce_orders_tax_non_negative"),
        CheckConstraint("total_amount >= 0", name="ck_ecommerce_orders_total_non_negative"),
        CheckConstraint(one_of("status", ORDER_STATUSES), name="ck_ecommerce_orders_status"),
        # Migration e5f6a7b8c9d0 (skipped with a warning on a database that
        # already holds duplicates; see its docstring).
        UniqueConstraint("payment_transaction_id", name="uq_ecommerce_orders_payment_transaction_id"),
    )

    order_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # FK to users.id (migration e6f7a8b9c0d1, gap-review S2).
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_ecommerce_orders_owner_user_id_users"),
        nullable=True,
    )
    customer_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    customer_email: Mapped[str] = mapped_column(String(255), nullable=False)
    items: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PAYMENT_AUTHORIZED", index=True)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    shipping_cost: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    shipping_tier: Mapped[str] = mapped_column(String(30), default="STANDARD")
    shipping_address: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    payment_transaction_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tracking_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    # The order's line rows, by line_no (S4). Read-only here: checkout adds the
    # rows itself. Orders placed before the table existed may have none yet;
    # the router then falls back to ``items``.
    lines: Mapped[List["EcomOrderLineModel"]] = relationship(
        "EcomOrderLineModel",
        order_by="EcomOrderLineModel.line_no",
        viewonly=True,
    )


class EcomReturnModel(Base):
    """Persistent storage for E-Commerce Product Returns and Refunds."""

    __tablename__ = "ecommerce_returns"
    # CHECKs from migration c8d9e0f1a2b3 (NOT VALID on PostgreSQL).
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_ecommerce_returns_quantity_positive"),
        CheckConstraint("refund_amount > 0", name="ck_ecommerce_returns_refund_amount_positive"),
        CheckConstraint(one_of("status", RETURN_STATUSES), name="ck_ecommerce_returns_status"),
    )

    return_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("ecommerce_orders.order_id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    # Migration e5f6a7b8c9d0 (NOT VALID on PostgreSQL): a return names a real product.
    sku: Mapped[str] = mapped_column(
        ForeignKey("ecommerce_products.sku", name="fk_ecommerce_returns_sku_products", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    refund_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="REQUESTED", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class EcomOrderLineModel(Base):
    """One line of an e-commerce order (gap review S4, migration f6a7b8c9d0e1).

    Checkout writes these rows in the same transaction as the order and still
    fills ``ecommerce_orders.items`` (JSON) the same way. Order reads use these
    rows (``EcomOrderModel.lines``) and fall back to the JSON when an order has none.
    Migration b3c4d5e6f7a8 backfills rows for orders placed before the table;
    ``scripts/db/backfill_order_lines.py`` is the optional manual re-run.

    ``sku`` has no foreign key to ``ecommerce_products``: checkout accepts a SKU
    that is not in the catalog (it tracks no stock for it), so a foreign key
    would turn those checkouts into errors.
    """

    __tablename__ = "ecommerce_order_lines"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_ecommerce_order_lines_order_line_no"),
        CheckConstraint("line_no >= 1", name="ck_ecommerce_order_lines_line_no_positive"),
        CheckConstraint("unit_price >= 0", name="ck_ecommerce_order_lines_unit_price_non_negative"),
        CheckConstraint("quantity > 0", name="ck_ecommerce_order_lines_quantity_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("ecommerce_orders.order_id", name="fk_ecommerce_order_lines_order_id", ondelete="CASCADE"),
        nullable=False,
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str] = mapped_column(Text, nullable=False)
    product_name: Mapped[str] = mapped_column(Text, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
