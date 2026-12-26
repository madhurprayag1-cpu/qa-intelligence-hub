"""E-Commerce Retail REST API & SUT Router.

Adheres strictly to AGENTS.md Sections 8, 9, 13, 21 and Phase 1B Blueprint:
- Production-grade synthetic SUT endpoints for Product catalog, Cart, Checkout, Order Lifecycle, and Returns.
- Dual-plane execution: PostgreSQL (SQLAlchemy models) is the source of truth for the catalog,
  orders and returns; the in-memory stores are a per-instance cache and the seed of a fresh
  database (roadmap P1-3). Serverless instances do not share memory, so a row another instance
  wrote is read from the database, never reported "not found" because this instance's memory lacks it.
- Strict tenant isolation with owner_user_id enforcing IDOR boundaries.
- Intentional defect simulation via header 'X-Simulate-Defect' (DEF-EC-001 through DEF-EC-006).
"""

import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, cast
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ValidationError
from app.core.timeutil import isoformat_utc, utc_now
from app.core.errors import _is_conflict, unprocessable
from sqlalchemy import ColumnElement, CursorResult, case, func, select, update
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.auth import User, get_current_domain_user, require_roles
from app.core.concurrency import serialized
from app.routers._domain_common import clear_stores, defect_catalog, store_lock
from app.core.ownership import assert_owner_or_role, is_privileged
from app.core.phone_masking import mask_phone_fields
from app.db.database import get_db
from app.models.ecommerce import EcomOrderLineModel, EcomOrderModel, EcomProductModel, EcomReturnModel
from app.schemas.common import ErrorDetail
from app.schemas.ecommerce import (
    CartValidateRequest,
    CartValidation,
    CheckoutResult,
    EcommerceDefectSummary,
    EcommerceOrderDetail,
    EcommerceOrderSummary,
    OrderStatusChange,
    RefundDisbursement,
)
from domains.ecommerce.defects import ECOMMERCE_DEFECT_REGISTRY, EcommerceDefectType
from domains.ecommerce.factories import ProductFactory, PromoCodeFactory
from domains.ecommerce.models import (
    CartItem,
    CheckoutRequest,
    Order,
    OrderStatus,
    PricingCalculator,
    Product,
    ProductCategory,
    ShippingTier,
)

logger = logging.getLogger("qahub.ecommerce")

router = APIRouter(prefix="/ecommerce", tags=["ecommerce-domain"])

# Serialises handlers that mutate this module's in-memory stores (see app.core.concurrency).
_STORE_LOCK = store_lock()

# Per-instance in-memory cache for synthetic e-commerce SUT execution. PostgreSQL is
# the source of truth for products, orders, returns and stock: memory is only updated
# after the database commit succeeded, and reads go to the database (_catalog_product,
# get_order). _PRODUCT_STORE also seeds an empty database; _PROMO_STORE holds the
# code-defined promos (there is no promo table or promo write route).
_PRODUCT_STORE: Dict[str, Product] = {}
_ORDER_STORE: Dict[str, Order] = {}
_REFUND_STORE: Dict[str, Dict[str, Any]] = {}
_PROMO_STORE: Dict[str, Any] = {}

# List endpoints are paginated (gap review M3).
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_DB_UNAVAILABLE_DETAIL = "E-commerce storage is temporarily unavailable. Retry later."


class OrderStatusUpdate(BaseModel):
    """Body of PUT /ecommerce/orders/{order_id}/status."""

    status: str = Field(
        ...,
        min_length=1,
        max_length=40,
        description="Target OrderStatus value (PAID is an alias of PAYMENT_AUTHORIZED).",
    )


class RefundCreate(BaseModel):
    """Body of POST /ecommerce/refunds."""

    return_id: str = Field(..., min_length=1, max_length=32)
    order_id: str = Field(..., min_length=1, max_length=32)
    amount: float = Field(..., gt=0, le=99_999_999.99, allow_inf_nan=False)
    sku: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=32,
        description=(
            "SKU of the returned product (422 if it is unknown or not in the order). "
            "Defaults to the order's first line item."
        ),
    )
    quantity: int = Field(default=1, ge=1, le=1_000_000)
    reason: str = Field(default="Customer Return", min_length=1, max_length=255)


def resolve_defect(header_value: Optional[str]) -> Optional[EcommerceDefectType]:
    """Map an X-Simulate-Defect header to exactly one E-commerce registry defect.

    Accepts a registry ID (``DEF-EC-004``) or that entry's exact
    ``EcommerceDefectType`` member name (``ORDER_STATE_DESYNC``). Anything else,
    including other domains' defect IDs, turns on no defect.
    """
    if not header_value:
        return None
    value = header_value.strip()
    if value in ECOMMERCE_DEFECT_REGISTRY:
        return EcommerceDefectType(value)
    member = EcommerceDefectType.__members__.get(value)
    if member is not None and member.value in ECOMMERCE_DEFECT_REGISTRY:
        return member
    return None


def _storage_unavailable(request: Request, action: str, exc: SQLAlchemyError) -> HTTPException:
    """Log a database failure with the request ID and build the 503 for the client.

    A value the database cannot store and a write that lost a race are not outages:
    those errors go on to the app's handlers (422 and 409, app.core.errors).
    """
    if isinstance(exc, DataError) or (isinstance(exc, IntegrityError) and _is_conflict(exc)):
        raise exc
    request_id = getattr(request.state, "request_id", None)
    logger.error(
        "ecommerce database error during %s (request_id=%s): %s",
        action,
        request_id,
        exc.__class__.__name__,
        exc_info=exc,
    )
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_DB_UNAVAILABLE_DETAIL)


def _new_id(prefix: str) -> str:
    """Random IDs: unlike len(store)+1 they do not repeat after a cold start."""
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


def _new_transaction_id() -> str:
    """Payment transaction ID: a full random UUID, unique like the column (S4); timestamps could repeat."""
    return f"TXN-EC-{uuid.uuid4().hex.upper()}"


def _category_value(product: Product) -> str:
    return product.category.value if hasattr(product.category, "value") else str(product.category)


def _product_row(product: Product) -> EcomProductModel:
    return EcomProductModel(
        sku=product.sku,
        name=product.name,
        category=_category_value(product),
        price=Decimal(str(product.price)),
        stock_quantity=product.stock_quantity,
        weight_kg=Decimal(str(product.weight_kg)),
        is_active=product.is_active,
    )


def _product_from_row(row: EcomProductModel, cached: Optional[Product]) -> Product:
    """The catalog product, with the database row as the source of truth (roadmap P1-3).

    Name, category, price, stock and active flag come from the row. A cached
    product keeps its weight (rows written before weights were stored hold
    0.50) and its negative stock, which only the OVERSELLING_RACE simulation
    shows (the database stores 0 there).
    """
    values: Dict[str, Any] = {
        "sku": row.sku,
        "name": row.name,
        "category": row.category,
        "price": float(row.price),
        "stock_quantity": row.stock_quantity,
        "weight_kg": float(row.weight_kg) if row.weight_kg is not None else 0.5,
        "is_active": bool(row.is_active) if row.is_active is not None else True,
    }
    if cached is not None:
        values["weight_kg"] = cached.weight_kg
        if cached.stock_quantity < 0:
            values["stock_quantity"] = cached.stock_quantity
    try:
        return Product.model_validate(values)
    except ValidationError:
        # A row the API would not accept (e.g. price 0 written by hand): show it as stored.
        return Product.model_construct(**values)


def _catalog_product(db: Session, sku: str) -> Optional[Product]:
    """The product as the database stores it, else this instance's seed copy, else None.

    The seed copy covers the built-in catalog before its rows are written (an
    empty database is filled on the first catalog read or checkout). Raises
    SQLAlchemyError; callers turn it into 503.
    """
    row = db.get(EcomProductModel, sku)
    if row is not None:
        return _product_from_row(row, _PRODUCT_STORE.get(sku))
    return _PRODUCT_STORE.get(sku)


def _sellable_product(db: Session, sku: str) -> Product:
    """The catalog product a cart line names: 404 for an unknown SKU, 400 for a discontinued product."""
    product = _catalog_product(db, sku)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Product {sku} not found.")
    if not product.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Product {sku} is discontinued.")
    return product


def _at_catalog_price(item: CartItem, product: Product) -> CartItem:
    """The cart line at the catalog's unit price: 400 when the client sent another one (compared in cents)."""
    if round(item.unit_price, 2) != round(product.price, 2):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Price mismatch for {item.sku}: client asserted {item.unit_price}, authoritative is {product.price}"
            ),
        )
    return item.model_copy(update={"unit_price": product.price})


def _seed_promos() -> Dict[str, Any]:
    summer = PromoCodeFactory.build_summer_sale()
    welcome = PromoCodeFactory.build_welcome_discount()
    return {summer.code: summer, welcome.code: welcome}


def _promo(code: Optional[str]) -> Any:
    """The promo for ``code`` (None if unknown). Promos are defined in code, the same on
    every instance; an emptied store still finds them."""
    if not code:
        return None
    return _PROMO_STORE.get(code) or _seed_promos().get(code)


def reset_ecommerce_store() -> None:
    """Resets in-memory stores and seeds initial catalog for hermetic test execution."""
    clear_stores(_PRODUCT_STORE, _ORDER_STORE, _REFUND_STORE, _PROMO_STORE)

    # Seed baseline synthetic products
    for p in ProductFactory.build_catalog():
        _PRODUCT_STORE[p.sku] = p

    # Seed baseline promos
    _PROMO_STORE.update(_seed_promos())


# Initialize at module load
reset_ecommerce_store()


@router.get("/products", response_model=List[Product])
def list_products(
    request: Request,
    category: Optional[ProductCategory] = None,
    in_stock_only: bool = False,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> List[Product]:
    """Retrieves product catalog with optional category and stock filtering.

    The database is the source of truth: products created or changed on any
    instance are listed with their stored name, price, stock and active flag.
    Order: the built-in catalog and products cached here first, then the other
    stored products by SKU. Paginated with limit (default 50, max 200) and offset.
    """
    try:
        # Synchronize initial DB catalog if empty
        if db.query(EcomProductModel).count() == 0:
            for p in list(_PRODUCT_STORE.values()):
                db.add(_product_row(p))
            try:
                db.commit()
            except IntegrityError as exc:
                if not _is_conflict(exc):
                    raise
                db.rollback()  # another request stored the catalog first: read its rows below
        rows = {row.sku: row for row in db.scalars(select(EcomProductModel).order_by(EcomProductModel.sku))}
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "list_products", exc)

    cached = list(_PRODUCT_STORE.values())
    cached_skus = {p.sku for p in cached}
    results = [_product_from_row(rows[p.sku], p) if p.sku in rows else p for p in cached]
    results += [_product_from_row(row, None) for sku, row in rows.items() if sku not in cached_skus]
    if category:
        results = [p for p in results if p.category == category]
    if in_stock_only:
        results = [p for p in results if p.stock_quantity > 0]
    return results[offset : offset + limit]


@router.post(
    "/products",
    status_code=status.HTTP_201_CREATED,
    response_model=Product,
    # Catalog management (roadmap P1-6): no merchant role exists, so admin only.
    dependencies=[Depends(require_roles([]))],
)
@serialized(_STORE_LOCK)
def create_product(
    product: Product,
    request: Request,
    db: Session = Depends(get_db),
) -> Product:
    """Creates or updates a product in the catalog and DB."""
    try:
        existing = db.get(EcomProductModel, product.sku)
        if existing:
            existing.name = product.name
            existing.category = _category_value(product)
            existing.price = Decimal(str(product.price))
            existing.stock_quantity = product.stock_quantity
            existing.weight_kg = Decimal(str(product.weight_kg))
            existing.is_active = product.is_active
        else:
            db.add(_product_row(product))
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "create_product", exc)

    _PRODUCT_STORE[product.sku] = product
    return product


@router.post(
    "/cart/validate",
    response_model=CartValidation,
    responses={400: {"model": ErrorDetail}, 404: {"model": ErrorDetail}, 503: {"model": ErrorDetail}},
)
def validate_cart(
    payload: CartValidateRequest,
    request: Request,
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Validates cart items and calculates subtotal, discounts, shipping, tax, and total.
    Products are looked up in the database (any instance's catalog changes count). 400 for an
    empty cart, a discontinued product or a unit price that is not the catalog's, 404 for an unknown
    SKU, 422 for a malformed item.
    Supports defect DEF-EC-005 (STALE_CART_INVENTORY): permits stale/inactive items, at the price sent.
    """
    is_stale_defect = resolve_defect(x_simulate_defect) is EcommerceDefectType.STALE_CART_INVENTORY
    if not payload.items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cart cannot be empty.")

    cart_items = [
        CartItem(
            sku=it.sku,
            product_name=it.product_name or it.name or it.sku,
            unit_price=it.unit_price,
            quantity=it.quantity,
        )
        for it in payload.items
    ]
    try:
        tier = ShippingTier(payload.shipping_tier)
    except ValueError:
        tier = ShippingTier.STANDARD

    promo = _promo(payload.promo_code)

    # Check every line against the catalog (the simulated stale cart skips this)
    if not is_stale_defect:
        try:
            cart_items = [_at_catalog_price(item, _sellable_product(db, item.sku)) for item in cart_items]
        except SQLAlchemyError as exc:
            db.rollback()
            raise _storage_unavailable(request, "validate_cart", exc)

    totals = PricingCalculator.calculate_cart(cart_items, shipping_tier=tier, promo=promo)
    return {
        "valid": True,
        "items_count": len(cart_items),
        "totals": totals,
        "applied_promo": promo.code if promo else None,
        "stale_cache_drift": is_stale_defect,
    }


@router.post(
    "/checkout",
    status_code=status.HTTP_201_CREATED,
    response_model=CheckoutResult,
    responses={
        400: {"model": ErrorDetail},
        404: {"model": ErrorDetail},
        409: {"model": ErrorDetail},
        503: {"model": ErrorDetail},
    },
)
@serialized(_STORE_LOCK)
def process_checkout(
    checkout_req: CheckoutRequest,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Executes checkout: inventory deduction, price reconciliation, and order creation.
    Persists order to PostgreSQL with tenant isolation; stock is decremented with a guarded
    UPDATE (stock >= quantity), so concurrent checkouts cannot oversell. 404 for an unknown SKU, 400 for
    a discontinued product or a unit price that is not the catalog's, 409 for too little stock, 503 if
    the database fails.
    Supports defects:
    - DEF-EC-001 (OVERSELLING_RACE): Bypasses stock check; the catalog shows negative stock
      (the database stores 0, which its CHECK constraint requires).
    - DEF-EC-002 (PROMO_STACKING_EXPLOIT): Allows double promo application resulting in negative/free total.
    - DEF-EC-003 (PRICE_TAMPERING_INJECTION): Accepts client-asserted total blindly without verification.
    """
    defect = resolve_defect(x_simulate_defect)
    is_oversell = defect is EcommerceDefectType.OVERSELLING_RACE
    is_promo_stack = defect is EcommerceDefectType.PROMO_STACKING_EXPLOIT
    is_price_tamper = defect is EcommerceDefectType.PRICE_TAMPERING_INJECTION

    # 1. Catalog check and price reconciliation. DEF-EC-003 trusts the client's prices, nothing else.
    items = checkout_req.items
    try:
        products = {item.sku: _sellable_product(db, item.sku) for item in items}
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "checkout", exc)

    if is_price_tamper and checkout_req.client_asserted_total is not None:
        total_amount = float(checkout_req.client_asserted_total)
        subtotal = total_amount
        discount = 0.0
        shipping = 0.0
        tax = 0.0
    else:
        items = [_at_catalog_price(item, products[item.sku]) for item in items]
        promo = _promo(checkout_req.promo_code)
        totals = PricingCalculator.calculate_cart(
            items,
            shipping_tier=checkout_req.shipping_tier,
            promo=promo,
        )

        if is_promo_stack:
            discount = totals["subtotal"] * 0.95
            total_amount = round(max(0.0, totals["subtotal"] - discount), 2)
            subtotal = totals["subtotal"]
            shipping = 0.0
            tax = 0.0
        else:
            subtotal = totals["subtotal"]
            discount = totals["discount_amount"]
            shipping = totals["shipping_cost"]
            tax = totals["tax_amount"]
            total_amount = totals["total_amount"]

    order_id = _new_id("ORD-EC")
    order = Order(
        order_id=order_id,
        customer_id=checkout_req.customer_id,
        customer_email=checkout_req.customer_email,
        items=items,
        status=OrderStatus.PAYMENT_AUTHORIZED,
        subtotal=subtotal,
        discount_amount=discount,
        shipping_cost=shipping,
        tax_amount=tax,
        total_amount=total_amount,
        shipping_tier=checkout_req.shipping_tier,
        shipping_address=checkout_req.shipping_address,
        payment_transaction_id=_new_transaction_id(),
    )

    # 2. Inventory allocation and order persistence in one transaction.
    new_stock: Dict[str, int] = {}
    shortage: Optional[tuple[str, int, int]] = None
    try:
        # Always in SKU order: two checkouts that share products lock their rows in the same
        # order, so neither can hold a row the other one waits for (no deadlock).
        for item in sorted(items, key=lambda it: it.sku):
            if db.get(EcomProductModel, item.sku) is None:  # built-in catalog product not stored yet
                db.add(_product_row(products[item.sku]))
                db.flush()
            stock_col = EcomProductModel.stock_quantity
            stmt = update(EcomProductModel).where(EcomProductModel.sku == item.sku)
            remaining: ColumnElement[int]
            if is_oversell:
                # DEF-EC-001: no stock check. The oversold count shows in the API
                # only; the database stops at 0 (ck_ecommerce_products_stock_non_negative).
                before = db.execute(select(stock_col).where(EcomProductModel.sku == item.sku)).scalar_one()
                remaining = case((stock_col >= item.quantity, stock_col - item.quantity), else_=0)
            else:
                stmt = stmt.where(stock_col >= item.quantity)
                remaining = stock_col - item.quantity
            # An UPDATE returns a CursorResult (it has rowcount); Session.execute is typed as Result.
            result = cast(
                CursorResult[Any],
                db.execute(stmt.values(stock_quantity=remaining).execution_options(synchronize_session=False)),
            )
            available = db.execute(select(stock_col).where(EcomProductModel.sku == item.sku)).scalar_one()
            if result.rowcount != 1:
                shortage = (item.sku, item.quantity, available)
                break
            new_stock[item.sku] = before - item.quantity if is_oversell else available

        if shortage is not None:
            db.rollback()
        else:
            db.add(
                EcomOrderModel(
                    order_id=order_id,
                    owner_user_id=current_user.id,
                    customer_id=checkout_req.customer_id,
                    customer_email=checkout_req.customer_email,
                    items=[it.model_dump() for it in items],
                    status=order.status.value,
                    subtotal=Decimal(str(subtotal)),
                    discount_amount=Decimal(str(discount)),
                    shipping_cost=Decimal(str(shipping)),
                    tax_amount=Decimal(str(tax)),
                    total_amount=Decimal(str(total_amount)),
                    shipping_tier=checkout_req.shipping_tier.value
                    if hasattr(checkout_req.shipping_tier, "value")
                    else str(checkout_req.shipping_tier),
                    shipping_address=mask_phone_fields(checkout_req.shipping_address),  # stored copy: phones masked
                    payment_transaction_id=order.payment_transaction_id,
                )
            )
            # S4 dual write: the same lines as rows, in the same transaction. Reads use the rows
            # (_order_lines) and fall back to the JSON for orders that have none.
            db.flush()
            db.add_all(
                EcomOrderLineModel(
                    order_id=order_id,
                    line_no=line_no,
                    sku=it.sku,
                    product_name=it.product_name,
                    unit_price=Decimal(str(it.unit_price)),
                    quantity=it.quantity,
                )
                for line_no, it in enumerate(items, start=1)
            )
            db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "checkout", exc)

    if shortage is not None:
        sku, requested, available = shortage
        if sku in _PRODUCT_STORE:
            _PRODUCT_STORE[sku].stock_quantity = available
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Insufficient inventory for {sku}: requested {requested}, available {available}",
        )

    for sku, stock in new_stock.items():
        if sku in _PRODUCT_STORE:  # a product only in the database has no cached copy here
            _PRODUCT_STORE[sku].stock_quantity = stock
    _ORDER_STORE[order_id] = order

    return {
        "order_id": order.order_id,
        "status": order.status.value,
        "total_amount": order.total_amount,
        "payment_authorized": True,
        "defect_injected": defect.value if defect else None,
    }


def _order_lines(db_order: EcomOrderModel) -> List[Dict[str, Any]]:
    """The order's lines as checkout stored them in ``items`` (``CartItem.model_dump()``).

    Read from ``ecommerce_order_lines`` (by line_no) when the order has rows there,
    else from the JSON column (orders placed before the table, not yet backfilled).
    The table holds all four keys checkout stores, so the shape and JSON types are
    the same either way: ``unit_price`` a float, ``quantity`` an int. Loading the
    rows may query the database; callers turn a SQLAlchemyError into 503.
    """
    rows = db_order.lines
    if not rows:
        return db_order.items or []
    return [
        {"sku": r.sku, "product_name": r.product_name, "unit_price": float(r.unit_price), "quantity": r.quantity}
        for r in rows
    ]


@router.get("/orders", response_model=List[EcommerceOrderSummary], responses={503: {"model": ErrorDetail}})
def list_orders(
    request: Request,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists orders belonging to the authenticated customer (admin/staff see all), newest first.

    Paginated with limit (default 50, max 200) and offset. No orders gives []; a database failure gives 503.
    """
    try:
        query = db.query(EcomOrderModel)
        if not is_privileged(current_user):
            query = query.filter(EcomOrderModel.owner_user_id == current_user.id)
        db_orders = (
            query.options(selectinload(EcomOrderModel.lines))  # one query for the page's lines, no N+1
            .order_by(EcomOrderModel.created_at.desc(), EcomOrderModel.order_id)
            .offset(offset)
            .limit(limit)
            .all()
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "list_orders", exc)

    return [
        {
            "order_id": o.order_id,
            "status": o.status,
            "total_amount": float(o.total_amount),
            "items": _order_lines(o),
            "owner_user_id": o.owner_user_id,
            "created_at": isoformat_utc(o.created_at) if o.created_at else "",
        }
        for o in db_orders
    ]


def _load_owned_order(
    request: Request, db: Session, order_id: str, current_user: User, action: str, *, lock: bool = False
) -> EcomOrderModel:
    """The order's DB row, or 404 when it is missing or owned by someone else.

    ``lock`` holds the row (SELECT ... FOR UPDATE) until the transaction ends, so what a
    handler checks on the order stays true until it has written, whichever instance it runs on.
    """
    try:
        db_order = db.get(EcomOrderModel, order_id, with_for_update=True if lock else None)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, action, exc)
    not_found = f"Order {order_id} not found."
    if db_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found)
    assert_owner_or_role(current_user, db_order.owner_user_id, not_found_detail=not_found)
    return db_order


@router.get(
    "/orders/{order_id}",
    response_model=EcommerceOrderDetail,
    responses={404: {"model": ErrorDetail}, 503: {"model": ErrorDetail}},
)
def get_order(
    order_id: str,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Retrieves order details by ID. Orders of other customers answer 404 (admin/staff excepted).

    The database row decides whether the order exists and its current status and
    tracking number (another instance may have changed them). The instance that
    created the order answers its full cached shape with those two fields from
    the row; any other instance answers the database record.
    """
    db_order = _load_owned_order(request, db, order_id, current_user, "get_order")

    order = _ORDER_STORE.get(order_id)
    if order:
        detail = order.model_dump()
        detail["status"] = db_order.status
        detail["tracking_number"] = db_order.tracking_number
        return detail

    try:
        items = _order_lines(db_order)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "get_order", exc)

    return {
        "order_id": db_order.order_id,
        "customer_id": db_order.customer_id,
        "customer_email": db_order.customer_email,
        "status": db_order.status,
        "total_amount": float(db_order.total_amount),
        "items": items,
        "owner_user_id": db_order.owner_user_id,
        "created_at": isoformat_utc(db_order.created_at) if db_order.created_at else "",
    }


def _return_sku(db: Session, order_id: str, lines: List[Dict[str, Any]], requested: Optional[str]) -> str:
    """The returned product's SKU, with its catalog row in the database (the return's foreign key).

    Defaults to the order's first line item. 422 when the SKU is not a catalog
    product or not in the order. Raises SQLAlchemyError; the caller turns it into 503.
    """
    ordered = [line["sku"] for line in lines if isinstance(line, dict) and line.get("sku")]
    sku = requested or next(iter(ordered), None)
    if not sku:
        raise unprocessable(f"Order {order_id} has no line items to return.", loc=("body", "sku"))
    product = None
    if db.get(EcomProductModel, sku) is None:
        product = _PRODUCT_STORE.get(sku)
        if product is None:
            raise unprocessable(f"Product {sku} not found.", loc=("body", "sku"))
    if sku not in ordered:
        raise unprocessable(f"Product {sku} is not in order {order_id}.", loc=("body", "sku"))
    if product is not None:
        db.add(_product_row(product))
        db.flush()
    return sku


def _check_refund_limits(
    db: Session, db_order: EcomOrderModel, lines: List[Dict[str, Any]], sku: str, quantity: int, amount: Decimal
) -> None:
    """409 when this return would refund more than the order's total or return more of ``sku`` than was bought.

    Counts every stored return of the order that was not rejected. The caller holds the
    order's row lock, so no other refund of this order can be added in between.
    """
    returned = case((EcomReturnModel.sku == sku, EcomReturnModel.quantity), else_=0)
    totals = db.execute(
        select(
            func.coalesce(func.sum(EcomReturnModel.refund_amount), 0),
            func.coalesce(func.sum(returned), 0),
        ).where(EcomReturnModel.order_id == db_order.order_id, EcomReturnModel.status != "REJECTED")
    ).one()
    refunded: Decimal = totals[0]
    already_returned: int = totals[1]
    if refunded + amount > db_order.total_amount:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Refund of {amount} exceeds what is left of order {db_order.order_id}: "
                f"total {db_order.total_amount}, already refunded {Decimal(refunded):.2f}."
            ),
        )
    bought = sum(line.get("quantity", 0) for line in lines if isinstance(line, dict) and line.get("sku") == sku)
    if already_returned + quantity > bought:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Return of {quantity} x {sku} exceeds order {db_order.order_id}: "
                f"bought {bought}, already returned {already_returned}."
            ),
        )


@router.put(
    "/orders/{order_id}/status",
    response_model=OrderStatusChange,
    responses={404: {"model": ErrorDetail}, 503: {"model": ErrorDetail}},
)
@serialized(_STORE_LOCK)
def update_order_status(
    order_id: str,
    payload: OrderStatusUpdate,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Transitions order state per strict state machine. Only the order's owner or admin/staff (404 otherwise).
    The order row is locked while the transition is checked, so of two conflicting changes only one passes.
    Supports defect DEF-EC-004 (ORDER_STATE_DESYNC): allows illegal status jumps.
    """
    db_order = _load_owned_order(request, db, order_id, current_user, "update_order_status", lock=True)

    target_status_str = payload.status
    if target_status_str == "PAID":
        target_status = OrderStatus.PAYMENT_AUTHORIZED
    else:
        try:
            target_status = OrderStatus(target_status_str)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid status {target_status_str}.")

    is_state_desync = resolve_defect(x_simulate_defect) is EcommerceDefectType.ORDER_STATE_DESYNC

    current_status = OrderStatus(db_order.status)
    if not is_state_desync and current_status != target_status:
        if not PricingCalculator.validate_transition(current_status, target_status):
            raise unprocessable(
                f"Illegal state transition from {current_status.value} to {target_status.value}.",
                loc=("body", "status"),
            )

    tracking_number = db_order.tracking_number
    if target_status == OrderStatus.SHIPPED and not tracking_number:
        tracking_number = f"TRK-USPS-{order_id.replace('-', '')}"[:64]

    try:
        db_order.status = target_status.value
        db_order.tracking_number = tracking_number
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "update_order_status", exc)

    order = _ORDER_STORE.get(order_id)
    if order:
        order.status = target_status
        order.tracking_number = tracking_number

    return {
        "order_id": order_id,
        "previous_status": current_status.value,
        "new_status": target_status.value,
        "state_desync_injected": is_state_desync,
    }


@router.post(
    "/refunds",
    status_code=status.HTTP_201_CREATED,
    response_model=RefundDisbursement,
    responses={404: {"model": ErrorDetail}, 409: {"model": ErrorDetail}, 503: {"model": ErrorDetail}},
)
@serialized(_STORE_LOCK)
def process_refund(
    payload: RefundCreate,
    request: Request,
    current_user: User = Depends(get_current_domain_user),
    db: Session = Depends(get_db),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
) -> Dict[str, Any]:
    """
    Processes product returns and disburses refunds for an order the caller owns (admin/staff excepted; 404 otherwise).
    Persists return record to PostgreSQL with tenant isolation. The amount is paid in whole cents (rounded half up).
    409 when the return_id was already paid, when all refunds of the order together would exceed its total,
    or when more units would come back than were bought.
    Supports defect DEF-EC-006 (REFUND_DOUBLE_CREDIT): allows duplicate payouts on identical return_id.
    """
    return_id = payload.return_id
    order_id = payload.order_id
    amount = Decimal(str(payload.amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise unprocessable("Refund amount must be at least 0.01.", loc=("body", "amount"))

    # Refunds must attach to a real order the caller may act on: check before any side effect.
    db_order = _load_owned_order(request, db, order_id, current_user, "process_refund", lock=True)

    is_double_credit = resolve_defect(x_simulate_defect) is EcommerceDefectType.REFUND_DOUBLE_CREDIT

    try:
        existing_return = db.get(EcomReturnModel, return_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _storage_unavailable(request, "process_refund", exc)
    already_disbursed = existing_return is not None or return_id in _REFUND_STORE

    if already_disbursed and not is_double_credit:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Refund already disbursed for return {return_id} (Idempotency Key Collision).",
        )

    # DB Persistence. Under DEF-EC-006 a duplicate payout keeps the first return row
    # (return_id is its primary key) and is reported in the response only.
    if existing_return is None:
        try:
            lines = _order_lines(db_order)
            sku = _return_sku(db, order_id, lines, payload.sku)
            _check_refund_limits(db, db_order, lines, sku, payload.quantity, amount)
            db.add(
                EcomReturnModel(
                    return_id=return_id,
                    order_id=order_id,
                    sku=sku,
                    quantity=payload.quantity,
                    reason=payload.reason,
                    refund_amount=amount,
                    status="DISBURSED",
                )
            )
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise _storage_unavailable(request, "process_refund", exc)

    disbursement = {
        "refund_id": _new_id("RFND"),
        "return_id": return_id,
        "order_id": order_id,
        "disbursed_amount": float(amount),
        "processed_at": utc_now().isoformat(),
        "duplicate_credit": already_disbursed and is_double_credit,
    }
    _REFUND_STORE[return_id] = disbursement
    return disbursement


@router.get("/defects", response_model=List[EcommerceDefectSummary])
async def list_ecommerce_defects() -> List[Dict[str, Any]]:
    """Returns documentation and simulation instructions for E-Commerce defect scenarios."""
    return defect_catalog(ECOMMERCE_DEFECT_REGISTRY)
