"""Request and response models for the e-commerce router (roadmap P1-2, P2-11).

The response models describe exactly what the routes returned before they
were typed: same keys, same order, same JSON types. Order reads take the lines
from ``ecommerce_order_lines`` (by ``line_no``), falling back to the
``ecommerce_orders.items`` JSON for an order that has no rows yet; both hold
what checkout stored, ``CartItem.model_dump()`` for each line, so
``EcommerceOrderLine`` repeats that shape in that key order (gap review S4).
"""

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from domains.ecommerce.models import OrderStatus


# Input caps for POST /ecommerce/cart/validate (roadmap P2-9). A catalog SKU has at most
# 32 characters; the limits leave room for any real cart.
CART_MAX_ITEMS = 200


class CartValidateItem(BaseModel):
    """One cart line to check. Keys other than these are ignored, as before the body was typed."""

    sku: str = Field(..., min_length=1, max_length=64)
    product_name: Optional[str] = Field(
        default=None, max_length=255, description="Line label; defaults to ``name``, then to the SKU."
    )
    name: Optional[str] = Field(default=None, max_length=255, description="Accepted in place of ``product_name``.")
    unit_price: float = Field(..., gt=0.0, le=99_999_999.99, allow_inf_nan=False)
    quantity: int = Field(..., gt=0, le=99, description="Quantity must be between 1 and 99")


class CartValidateRequest(BaseModel):
    """Body of POST /ecommerce/cart/validate (roadmap P1-2: typed, was ``Dict[str, Any]``).

    Every key is optional so the old answers stay: a missing or empty ``items``
    list is 400 "Cart cannot be empty.", and a ``shipping_tier`` that is not a
    ShippingTier value is priced as STANDARD.
    """

    items: List[CartValidateItem] = Field(default_factory=list, max_length=CART_MAX_ITEMS)
    shipping_tier: str = Field(
        default="STANDARD", max_length=32, description="A ShippingTier value; anything else is priced as STANDARD."
    )
    promo_code: Optional[str] = Field(
        default=None, max_length=64, description="Promo code; an unknown code applies no discount."
    )


class CartTotals(BaseModel):
    """Totals computed by the pricing engine for a cart."""

    subtotal: float
    discount_amount: float
    shipping_cost: float
    tax_amount: float
    total_amount: float


class CartValidation(BaseModel):
    """POST /ecommerce/cart/validate."""

    valid: bool
    items_count: int
    totals: CartTotals
    applied_promo: Optional[str] = Field(description="Code of the promo applied, or null.")
    stale_cache_drift: bool = Field(description="True when DEF-EC-005 (STALE_CART_INVENTORY) was simulated.")


class CheckoutResult(BaseModel):
    """POST /ecommerce/checkout."""

    order_id: str
    status: OrderStatus
    total_amount: float
    payment_authorized: bool
    defect_injected: Optional[str] = Field(description="ID of the simulated defect (e.g. DEF-EC-001), or null.")


class EcommerceOrderLine(BaseModel):
    """One stored order line: the cart line as checkout saved it (``CartItem.model_dump()``)."""

    sku: str
    product_name: str
    unit_price: float
    quantity: int


class EcommerceOrderSummary(BaseModel):
    """One row of GET /ecommerce/orders, read from the database."""

    order_id: str
    status: str
    total_amount: float
    items: List[EcommerceOrderLine] = Field(description="Order lines as stored at checkout.")
    owner_user_id: Optional[int]
    created_at: str = Field(description="ISO 8601 creation time, or an empty string when unknown.")


class EcommerceOrderDetail(BaseModel):
    """GET /ecommerce/orders/{order_id}.

    Two shapes, both starting with the three keys declared here:

    * the instance that created the order answers the full order: ``items``,
      ``status``, ``subtotal``, ``discount_amount``, ``shipping_cost``,
      ``tax_amount``, ``total_amount``, ``shipping_tier``, ``shipping_address``,
      ``payment_transaction_id``, ``created_at``, ``tracking_number``;
    * any other instance answers the database record: ``status``,
      ``total_amount``, ``items``, ``owner_user_id``, ``created_at``.

    The other keys stay open (``additionalProperties``) so both shapes pass
    through unchanged, in their own key order.
    """

    model_config = ConfigDict(extra="allow")

    order_id: str
    customer_id: str
    customer_email: str


class OrderStatusChange(BaseModel):
    """PUT /ecommerce/orders/{order_id}/status."""

    order_id: str
    previous_status: OrderStatus
    new_status: OrderStatus
    state_desync_injected: bool = Field(description="True when DEF-EC-004 (ORDER_STATE_DESYNC) was simulated.")


class RefundDisbursement(BaseModel):
    """POST /ecommerce/refunds."""

    refund_id: str
    return_id: str
    order_id: str
    disbursed_amount: float
    processed_at: str = Field(description="ISO 8601 UTC time of the disbursement.")
    duplicate_credit: bool = Field(description="True when DEF-EC-006 (REFUND_DOUBLE_CREDIT) paid a return twice.")


class EcommerceDefectSummary(BaseModel):
    """One scenario in GET /ecommerce/defects."""

    id: str
    code: str
    name: str
    category: str
    affected_endpoint: str
    description: str
    how_to_reproduce: str
    expected_qa_detection: str
    headers: Dict[str, str]
