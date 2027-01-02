import React, { useEffect, useRef, useState } from "react";
import {
  isAbortError,
  processEcommerceRefund,
  updateEcommerceOrderStatus,
  validateEcommerceCart,
  type CartLine,
  type EcommerceOrder,
} from "../api";
import { DemoNote } from "../demo/DemoNote";
import { DEMO_ECOMMERCE_API, REAL_ECOMMERCE_API } from "../demo/ecommerceApi";
import { HEALTH_CHECK_FAILED, useDemoReads } from "../hooks/useDemoReads";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { EmptyState, LoadError, LoadingSkeleton } from "./DataState";
import { DefectSwitchOffNote, HiddenInDemoNotice } from "./HiddenInDemo";
import { useDemoWrites, useReadOnlyDemo, writeActionProps } from "./ReadOnlyDemoContext";
import { StatusBanner } from "./SectionBanners";
import { ErrorBoundary } from "./ErrorBoundary";
import { EcommerceCatalogView } from "./EcommerceCatalogView";
import type {
  CartTotals,
  EcommerceProduct,
  RefundDisbursement,
} from "../types";

function EcommerceViewInner({ readOnlyDemo: readOnlyDemoProp }: { readOnlyDemo?: boolean } = {}) {
  const readOnlyDemoShell = useReadOnlyDemo(readOnlyDemoProp);
  // On the confirmed read-only public site the checkout journey runs as a browser-only demo.
  const demoWrites = useDemoWrites() && readOnlyDemoProp === undefined;
  const readOnlyDemo = readOnlyDemoShell && !demoWrites;
  const { demoReads, recheck } = useDemoReads(readOnlyDemo);
  const defectsOff = demoWrites || demoReads === "hidden";
  // Real API, or the tab-only demo copy of it.
  const api = demoWrites ? DEMO_ECOMMERCE_API : REAL_ECOMMERCE_API;
  // State: Catalog
  const [products, setProducts] = useState<EcommerceProduct[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string>("");
  const [inStockOnly, setInStockOnly] = useState(false);

  // State: Cart
  const [cart, setCart] = useState<CartLine[]>([]);
  const [shippingTier, setShippingTier] = useState<string>("STANDARD");
  const [promoCode, setPromoCode] = useState<string>("");
  const [cartTotals, setCartTotals] = useState<CartTotals | null>(null);

  // State: Checkout Form
  const [customerId, setCustomerId] = useState("CUST-EC-901");
  const [customerEmail, setCustomerEmail] = useState("buyer@qahub.io");
  const [street, setStreet] = useState("123 Quality Engineering Blvd");
  const [city, setCity] = useState("San Francisco");
  const [postalCode, setPostalCode] = useState("94105");
  const [country, setCountry] = useState("US");
  const [checkoutDefect, setCheckoutDefect] = useState<string>("");
  const [lastOrder, setLastOrder] = useState<{
    order_id: string;
    status: string;
    total_amount: number;
  } | null>(null);

  // State: Order Lifecycle & History
  const [orders, setOrders] = useState<EcommerceOrder[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<string>("");
  const [targetOrderStatus, setTargetOrderStatus] = useState<string>("PROCESSING");
  const [orderDefect, setOrderDefect] = useState<string>("");

  // State: Returns & RMA Refunds
  const [rmaId, setRmaId] = useState("RMA-EC-1001");
  const [rmaOrderId, setRmaOrderId] = useState("");
  const rmaOrderEditingStarted = useRef(false);
  // First product of the seeded catalog (domains/ecommerce/factories.py); a SKU
  // outside the catalog is rejected by the returns endpoint.
  const [rmaSku, setRmaSku] = useState("SKU-ECOM-1001");
  const [rmaAmount, setRmaAmount] = useState("79.99");
  const [rmaReason, setRmaReason] = useState("Defective audio jack");
  const [refundDefect, setRefundDefect] = useState<string>("");
  const [lastRefund, setLastRefund] = useState<RefundDisbursement | null>(null);

  // Feedback & Loading
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Catalog and order list loads: errors are shown, never turned into empty lists.
  const [productsLoading, setProductsLoading] = useState(true);
  const [productsError, setProductsError] = useState<string | null>(null);
  const [ordersLoading, setOrdersLoading] = useState(true);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const latestProducts = useLatestRequest();
  const latestOrders = useLatestRequest();

  const loadProducts = async (category: string = selectedCategory, stockOnly: boolean = inStockOnly) => {
    setProductsLoading(true);
    setProductsError(null);
    try {
      const items = await latestProducts((signal) =>
        api.fetchEcommerceProducts(category || undefined, stockOnly, { signal })
      );
      setProducts(items);
      // Preload 1 sample item into cart if empty
      const [first] = items;
      if (first) {
        setCart((prev) =>
          prev.length > 0
            ? prev
            : [{ sku: first.sku, product_name: first.name, quantity: 1, unit_price: first.price }]
        );
      }
      setProductsLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setProducts([]);
      setProductsError(err instanceof Error ? err.message : "Failed to fetch products");
      setProductsLoading(false);
    }
  };

  const loadOrders = async () => {
    // The public demo hides order records, so nothing may request them there.
    if (demoReads !== "allowed") return;
    setOrdersLoading(true);
    setOrdersError(null);
    try {
      const list = await latestOrders((signal) => api.fetchEcommerceOrders({ signal }));
      setOrders(list);
      const [latest] = list;
      if (latest) {
        setSelectedOrderId((prev) => prev || latest.order_id);
        // Once the user starts editing, an empty field may be between clear and type.
        // Never insert another order ID during or after that user interaction.
        setRmaOrderId((prev) => prev || (rmaOrderEditingStarted.current ? "" : latest.order_id));
      }
      setOrdersLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setOrdersError(err instanceof Error ? err.message : "Failed to fetch orders");
      setOrdersLoading(false);
    }
  };

  useEffect(() => {
    // Deferred one tick so the loader's state updates run outside the effect body.
    const timer = setTimeout(() => {
      void loadProducts("", false);
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The catalog may have loaded from the server before /health confirmed the public demo;
  // load it again through the demo copy so this tab's earlier purchases come off the stock.
  useEffect(() => {
    if (!demoWrites) return;
    const timer = setTimeout(() => {
      void loadProducts();
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoWrites]);

  useEffect(() => {
    if (demoReads === "checking" || demoReads === "unknown") return;
    const timer = setTimeout(() => {
      // Products that failed during an outage come back with the backend.
      if (productsError) void loadProducts();
      void loadOrders();
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoReads]);

  const reloadProducts = () => {
    recheck();
    void loadProducts();
  };
  const retryOrders = () => {
    if (!recheck()) void loadOrders();
  };

  // Add product to cart
  const handleAddToCart = (product: EcommerceProduct) => {
    setCart((prev) => {
      const existing = prev.find((item) => item.sku === product.sku);
      if (existing) {
        return prev.map((item) =>
          item.sku === product.sku ? { ...item, quantity: item.quantity + 1 } : item
        );
      }
      return [...prev, { sku: product.sku, product_name: product.name, quantity: 1, unit_price: product.price }];
    });
    setSuccessMsg(`Added ${product.name} to cart.`);
  };

  // Adjust cart item quantity
  const handleUpdateQuantity = (sku: string, delta: number) => {
    setCart((prev) =>
      prev
        .map((item) => (item.sku === sku ? { ...item, quantity: item.quantity + delta } : item))
        .filter((item) => item.quantity > 0)
    );
  };

  // 1. Validate Cart & Server-Authoritative Pricing Calculation
  const handleValidateCart = async () => {
    if (cart.length === 0) {
      setError("Shopping cart is empty. Add products to validate.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await validateEcommerceCart({
        items: cart,
        shipping_tier: shippingTier,
        promo_code: promoCode.trim() || undefined,
      });
      setCartTotals(res.totals);
      setSuccessMsg(
        `Cart validated: Subtotal $${res.totals.subtotal.toFixed(2)}, Total: $${res.totals.total_amount.toFixed(2)}.`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Cart validation failed");
    } finally {
      setLoading(false);
    }
  };

  // 2. Server-Authoritative Checkout
  const handleCheckout = async (e: React.FormEvent) => {
    e.preventDefault();
    if (cart.length === 0) {
      setError("Cannot checkout an empty cart.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const payload = {
        cart_id: `CART-${Date.now()}`,
        payment_method: "CREDIT_CARD",
        customer_id: customerId,
        customer_email: customerEmail,
        items: cart,
        shipping_tier: shippingTier,
        shipping_address: { street, city, postal_code: postalCode, country },
        promo_code: promoCode.trim() || undefined,
      };

      const res = await api.processEcommerceCheckout(
        payload,
        checkoutDefect ? checkoutDefect : undefined
      );

      setLastOrder(res);
      setSuccessMsg(
        `Order ${res.order_id} AUTHORIZED! Authoritative total: $${res.total_amount.toFixed(2)}.`
      );

      // Pre-populate RMA order ID with latest order
      setRmaOrderId(res.order_id);
      const [firstLine] = cart;
      if (firstLine) setRmaSku(firstLine.sku);

      // Clear cart & refresh orders
      setCart([]);
      setCartTotals(null);
      await loadOrders();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Checkout failed");
    } finally {
      setLoading(false);
    }
  };

  // 3. Update Order Status
  const handleUpdateOrderStatus = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedOrderId) {
      setError("Select an order to update status.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await updateEcommerceOrderStatus(
        selectedOrderId,
        targetOrderStatus,
        orderDefect ? orderDefect : undefined
      );

      setSuccessMsg(
        `Order ${res.order_id} status updated: transitioned from ${res.previous_status} to ${res.new_status}.`
      );
      await loadOrders();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Order status update failed");
    } finally {
      setLoading(false);
    }
  };

  // 4. Process Refund / Return
  const handleProcessRefund = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const amt = parseFloat(rmaAmount);
      if (isNaN(amt) || amt <= 0) throw new Error("Enter valid refund amount");

      const res = await processEcommerceRefund(
        {
          return_id: rmaId,
          order_id: rmaOrderId,
          sku: rmaSku,
          quantity: 1,
          reason: rmaReason,
          amount: amt,
        },
        refundDefect ? refundDefect : undefined
      );

      setLastRefund(res);
      setSuccessMsg(
        `Refund ${res.refund_id} disbursed: $${res.disbursed_amount.toFixed(2)} for Return ${res.return_id}.`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Refund processing failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="domain-view ecommerce-view" data-testid="ecommerce-view">
      {/* Banner */}
      <section className="domain-banner" data-testid="ecommerce-banner">
        <div className="domain-banner-header">
          <div className="domain-badge-group">
            <span className="domain-pill" style={{ background: "var(--warning-bg)", color: "var(--warning-text)", border: "1px solid var(--warning-border)" }}>
              🛒 E-COMMERCE RETAIL SUT
            </span>
            <span className="domain-standard-tag">Server-Authoritative Pricing • Atomic Inventory • Order Lifecycle • Idempotent RMA</span>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => {
              reloadProducts();
              void loadOrders();
            }}
            data-testid="ecommerce-refresh-btn"
          >
            {demoReads === "hidden" ? "🔄 Refresh Catalog" : "🔄 Refresh Catalog & Orders"}
          </button>
        </div>
        <p className="domain-desc">
          Execute realistic E-Commerce retail journeys: Catalog browsing, dynamic cart price validation,
          server-authoritative checkout with inventory allocation, order state machine lifecycle tracking, and idempotent RMA refund disbursements.
        </p>
      </section>

      {/* Global Alerts */}
      {error && (
        <StatusBanner tone="danger" testId="ecommerce-error-banner">
          {error}
        </StatusBanner>
      )}

      {successMsg && !error && (
        <StatusBanner tone="success" testId="ecommerce-success-banner">
          {successMsg}
        </StatusBanner>
      )}

      <div className="domain-grid">
        {/* LEFT COLUMN: Catalog & Cart */}
        <div className="domain-card-column">
          {/* Product Catalog */}
          <EcommerceCatalogView
            products={products}
            selectedCategory={selectedCategory}
            inStockOnly={inStockOnly}
            productsLoading={productsLoading}
            productsError={productsError}
            onCategoryChange={(category) => {
              setSelectedCategory(category);
              void loadProducts(category, inStockOnly);
            }}
            onStockOnlyChange={(stockOnly) => {
              setInStockOnly(stockOnly);
              void loadProducts(selectedCategory, stockOnly);
            }}
            onRetry={reloadProducts}
            onAddToCart={handleAddToCart}
          />

          {/* Cart & Authoritative Pricing */}
          <section className="form-card mt-4" data-testid="cart-section">
            <div className="card-header-styled">
              <span className="step-num">2</span>
              <div>
                <h3>Shopping Cart & Authoritative Price Validation</h3>
                <p className="subtext">Calculate server-authoritative taxes, shipping fees, and promotional discounts</p>
              </div>
            </div>

            {cart.length === 0 ? (
              <EmptyState>Your cart is empty. Add items from the catalog above.</EmptyState>
            ) : (
              <div className="cart-items-table mt-2">
                <table className="data-table" data-testid="cart-items-table">
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th>Unit Price</th>
                      <th>Qty</th>
                      <th>Subtotal</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cart.map((item) => (
                      <tr key={item.sku} data-testid={`cart-row-${item.sku}`}>
                        <td>
                          <strong>{item.product_name}</strong>
                          <div className="text-xs text-secondary">{item.sku}</div>
                        </td>
                        <td>${item.unit_price.toFixed(2)}</td>
                        <td>
                          <div className="qty-controls">
                            <button
                              type="button"
                              className="qty-btn"
                              onClick={() => handleUpdateQuantity(item.sku, -1)}
                              data-testid={`qty-minus-${item.sku}`}
                            >
                              -
                            </button>
                            <span className="qty-display" data-testid={`qty-val-${item.sku}`}>
                              {item.quantity}
                            </span>
                            <button
                              type="button"
                              className="qty-btn"
                              onClick={() => handleUpdateQuantity(item.sku, 1)}
                              data-testid={`qty-plus-${item.sku}`}
                            >
                              +
                            </button>
                          </div>
                        </td>
                        <td><strong>${(item.unit_price * item.quantity).toFixed(2)}</strong></td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-secondary btn-xs"
                            onClick={() => handleUpdateQuantity(item.sku, -item.quantity)}
                            data-testid={`remove-item-${item.sku}`}
                          >
                            ✕
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="form-row mt-3">
              <div className="form-group flex-1">
                <label htmlFor="ec-shipping-tier">Shipping Method</label>
                <select
                  id="ec-shipping-tier"
                  value={shippingTier}
                  onChange={(e) => setShippingTier(e.target.value)}
                  data-testid="select-shipping-tier"
                >
                  <option value="STANDARD">Standard ($4.99 • 3-5 days)</option>
                  <option value="EXPRESS">Express ($14.99 • 2 days)</option>
                  <option value="OVERNIGHT">Overnight ($29.99 • 1 day)</option>
                </select>
              </div>
              <div className="form-group flex-1">
                <label htmlFor="ec-promo-code">Promo Code (e.g. SUMMER20)</label>
                <input
                  id="ec-promo-code"
                  type="text"
                  placeholder="SUMMER20 or WELCOME10"
                  value={promoCode}
                  onChange={(e) => setPromoCode(e.target.value)}
                  data-testid="input-promo-code"
                />
              </div>
            </div>

            <button
              type="button"
              className="btn btn-secondary btn-block mt-2"
              onClick={() => void handleValidateCart()}
              disabled={loading || cart.length === 0}
              data-testid="validate-cart-btn"
            >
              🧾 Validate & Compute Authoritative Totals
            </button>

            {/* Cart Totals Display */}
            {cartTotals && (
              <div className="status-box mt-3" data-testid="cart-totals-box">
                <div className="price-breakdown-grid">
                  <div className="price-line">
                    <span>Subtotal:</span>
                    <strong>${cartTotals.subtotal.toFixed(2)}</strong>
                  </div>
                  <div className="price-line">
                    <span>Discount:</span>
                    <strong style={{ color: "var(--success-text)" }}>-${cartTotals.discount_amount.toFixed(2)}</strong>
                  </div>
                  <div className="price-line">
                    <span>Shipping:</span>
                    <span>${cartTotals.shipping_cost.toFixed(2)}</span>
                  </div>
                  <div className="price-line">
                    <span>Tax (8%):</span>
                    <span>${cartTotals.tax_amount.toFixed(2)}</span>
                  </div>
                  <hr className="divider mt-1" />
                  <div className="price-line total-line mt-1">
                    <span>Total Authoritative Amount:</span>
                    <strong data-testid="cart-total-amount" style={{ fontSize: "18px", color: "var(--primary-hover)" }}>
                      ${cartTotals.total_amount.toFixed(2)}
                    </strong>
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>

        {/* RIGHT COLUMN: Server-Authoritative Checkout & Order Lifecycle */}
        <div className="domain-card-column">
          {/* Checkout Card */}
          <section className="form-card" data-testid="checkout-section">
            <div className="card-header-styled">
              <span className="step-num">3</span>
              <div>
                <h3>Server-Authoritative Checkout</h3>
                <p className="subtext">Commit purchase, deduct inventory, and authorize payment</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleCheckout(e)} data-testid="checkout-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ec-cust-id">Customer ID</label>
                  <input
                    id="ec-cust-id"
                    type="text"
                    value={customerId}
                    onChange={(e) => setCustomerId(e.target.value)}
                    required
                    data-testid="input-customer-id"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-cust-email">Customer Email</label>
                  <input
                    id="ec-cust-email"
                    type="email"
                    value={customerEmail}
                    onChange={(e) => setCustomerEmail(e.target.value)}
                    required
                    data-testid="input-customer-email"
                  />
                </div>
              </div>

              <div className="form-group">
                <label htmlFor="ec-street">Shipping Street Address</label>
                <input
                  id="ec-street"
                  type="text"
                  value={street}
                  onChange={(e) => setStreet(e.target.value)}
                  required
                  data-testid="input-shipping-street"
                />
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ec-city">City</label>
                  <input
                    id="ec-city"
                    type="text"
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    required
                    data-testid="input-shipping-city"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-zip">Postal Code</label>
                  <input
                    id="ec-zip"
                    type="text"
                    value={postalCode}
                    onChange={(e) => setPostalCode(e.target.value)}
                    required
                    data-testid="input-shipping-zip"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-country">Country</label>
                  <input
                    id="ec-country"
                    type="text"
                    value={country}
                    onChange={(e) => setCountry(e.target.value)}
                    required
                    data-testid="input-shipping-country"
                  />
                </div>
              </div>

              {/* Defect injection hook for checkout */}
              <div className="defect-hook-box">
                <label htmlFor="ec-checkout-defect" className="defect-label">
                  🧪 QA Checkout Defect Hook:
                </label>
                <select
                  id="ec-checkout-defect"
                  value={checkoutDefect}
                  onChange={(e) => setCheckoutDefect(e.target.value)}
                  data-testid="select-checkout-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "ec-checkout-defect-off" : undefined}
                >
                  <option value="">None (Standard Authoritative Reconciliation)</option>
                  <option value="DEF-EC-001">
                    DEF-EC-001: Overselling Race Condition (Bypass stock check)
                  </option>
                  <option value="OVERSELLING_RACE">
                    OVERSELLING_RACE (DEF-EC-001)
                  </option>
                  <option value="DEF-EC-002">
                    DEF-EC-002: Promo Stacking Exploit (Excessive discount drift)
                  </option>
                  <option value="PROMO_STACKING_EXPLOIT">
                    PROMO_STACKING_EXPLOIT (DEF-EC-002)
                  </option>
                  <option value="DEF-EC-003">
                    DEF-EC-003: Price Tampering Injection (Accept client asserted total)
                  </option>
                  <option value="PRICE_TAMPERING_INJECTION">
                    PRICE_TAMPERING_INJECTION (DEF-EC-003)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="ec-checkout-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block mt-3"
                {...writeActionProps(readOnlyDemo, loading || cart.length === 0)}
                data-testid="submit-checkout-btn"
              >
                {loading ? "Authorizing..." : "💳 Authorize Payment & Place Order"}
              </button>
            </form>

            {/* Confirmed Order Banner */}
            {lastOrder && (
              <div className="status-box mt-4" data-testid="order-confirmation-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="checkout-order-id">
                    ORDER: {lastOrder.order_id}
                  </span>
                  <span className="status-pill status-pill-online">
                    STATUS: {lastOrder.status}
                  </span>
                </div>
                <div className="patient-meta-grid mt-2">
                  <div>
                    <span className="meta-label">Authoritative Total:</span>
                    <strong data-testid="checkout-total-amount" style={{ color: "var(--primary-hover)" }}>
                      ${lastOrder.total_amount.toFixed(2)}
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Payment Authorization:</span>
                    <span style={{ color: "var(--success-text)" }}>SUCCESS (CAPTURED)</span>
                  </div>
                </div>
              </div>
            )}
          </section>

          {/* Order Lifecycle Pipeline */}
          <section className="form-card mt-4" data-testid="order-lifecycle-section">
            <div className="card-header-styled">
              <span className="step-num">4</span>
              <div>
                <h3>Order Lifecycle State Machine</h3>
                <p className="subtext">Advance order state through strict FSM validation transitions</p>
              </div>
            </div>

            {demoWrites && (
              <DemoNote what="Adding to the cart, checking out and seeing your orders work here; order status changes and refunds stay off." />
            )}
            {demoReads === "hidden" && (
              <HiddenInDemoNotice testId="ecommerce-orders-hidden">
                This public site does not send order records to visitors. The product catalog and the cart check still work.
              </HiddenInDemoNotice>
            )}
            <form onSubmit={(e) => void handleUpdateOrderStatus(e)} data-testid="order-status-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ec-select-order">Select Order</label>
                  {(demoReads === "checking" || (demoReads === "allowed" && ordersLoading)) && orders.length === 0 && (
                    <LoadingSkeleton rows={1} label="Loading orders…" testId="orders-loading" />
                  )}
                  {(demoReads === "unknown" || (demoReads === "allowed" && ordersError)) && (
                    <LoadError
                      title="Orders unavailable"
                      message={demoReads === "unknown" ? HEALTH_CHECK_FAILED : ordersError ?? ""}
                      onRetry={retryOrders}
                      testId="orders-load-error"
                    />
                  )}
                  <select
                    id="ec-select-order"
                    value={selectedOrderId}
                    onChange={(e) => setSelectedOrderId(e.target.value)}
                    data-testid="select-order-id"
                  >
                    {orders.map((o) => (
                      <option key={o.order_id} value={o.order_id}>
                        {o.order_id} ({o.status} • ${o.total_amount.toFixed(2)})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-target-status">Target Status</label>
                  <select
                    id="ec-target-status"
                    value={targetOrderStatus}
                    onChange={(e) => setTargetOrderStatus(e.target.value)}
                    data-testid="select-target-status"
                  >
                    <option value="PAID">PAID</option>
                    <option value="PROCESSING">PROCESSING</option>
                    <option value="SHIPPED">SHIPPED</option>
                    <option value="DELIVERED">DELIVERED</option>
                    <option value="CANCELLED">CANCELLED</option>
                  </select>
                </div>
              </div>

              {/* Defect injection hook for lifecycle */}
              <div className="defect-hook-box">
                <label htmlFor="ec-lifecycle-defect" className="defect-label">
                  🧪 QA Lifecycle Defect Hook:
                </label>
                <select
                  id="ec-lifecycle-defect"
                  value={orderDefect}
                  onChange={(e) => setOrderDefect(e.target.value)}
                  data-testid="select-lifecycle-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "ec-lifecycle-defect-off" : undefined}
                >
                  <option value="">None (Enforce FSM State Machine)</option>
                  <option value="DEF-EC-004">
                    DEF-EC-004: State Machine Desync (Permits illegal status jump)
                  </option>
                  <option value="ORDER_STATE_DESYNC">
                    ORDER_STATE_DESYNC (DEF-EC-004)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="ec-lifecycle-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-secondary btn-block mt-2"
                {...writeActionProps(readOnlyDemoShell, loading || !selectedOrderId)}
                data-testid="submit-status-update-btn"
              >
                {loading ? "Updating..." : "🔄 Transition Order Status"}
              </button>
            </form>
          </section>

          {/* Returns & RMA Refunds */}
          <section className="form-card mt-4" data-testid="returns-section">
            <div className="card-header-styled">
              <span className="step-num">5</span>
              <div>
                <h3>Returns & Idempotent RMA Refunds</h3>
                <p className="subtext">Process product returns with idempotency collision protection</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleProcessRefund(e)} data-testid="refund-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ec-rma-id">Return ID (RMA)</label>
                  <input
                    id="ec-rma-id"
                    type="text"
                    value={rmaId}
                    onChange={(e) => setRmaId(e.target.value)}
                    required
                    data-testid="input-rma-id"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-rma-order">Order ID</label>
                  <input
                    id="ec-rma-order"
                    type="text"
                    value={rmaOrderId}
                    onFocus={() => { rmaOrderEditingStarted.current = true; }}
                    onChange={(e) => setRmaOrderId(e.target.value)}
                    placeholder="e.g. ORD-EC-1001"
                    required
                    data-testid="input-rma-order-id"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ec-rma-sku">Returned Product SKU</label>
                  <input
                    id="ec-rma-sku"
                    type="text"
                    value={rmaSku}
                    onChange={(e) => setRmaSku(e.target.value)}
                    required
                    data-testid="input-rma-sku"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ec-rma-amount">Refund Amount ($)</label>
                  <input
                    id="ec-rma-amount"
                    type="number"
                    step="0.01"
                    value={rmaAmount}
                    onChange={(e) => setRmaAmount(e.target.value)}
                    required
                    data-testid="input-rma-amount"
                  />
                </div>
              </div>

              <div className="form-group">
                <label htmlFor="ec-rma-reason">Return Reason</label>
                <input
                  id="ec-rma-reason"
                  type="text"
                  value={rmaReason}
                  onChange={(e) => setRmaReason(e.target.value)}
                  required
                  data-testid="input-rma-reason"
                />
              </div>

              {/* Defect injection hook for refund */}
              <div className="defect-hook-box">
                <label htmlFor="ec-refund-defect" className="defect-label">
                  🧪 QA Refund Defect Hook:
                </label>
                <select
                  id="ec-refund-defect"
                  value={refundDefect}
                  onChange={(e) => setRefundDefect(e.target.value)}
                  data-testid="select-refund-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "ec-refund-defect-off" : undefined}
                >
                  <option value="">None (Enforce Idempotent Disbursement)</option>
                  <option value="DEF-EC-006">
                    DEF-EC-006: Duplicate Refund Double Credit (Collision Bypass)
                  </option>
                  <option value="REFUND_DOUBLE_CREDIT">
                    REFUND_DOUBLE_CREDIT (DEF-EC-006)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="ec-refund-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-secondary btn-block mt-2"
                {...writeActionProps(readOnlyDemoShell, loading)}
                data-testid="submit-refund-btn"
              >
                {loading ? "Processing..." : "💸 Disburse RMA Refund"}
              </button>
            </form>

            {lastRefund && (
              <div className="status-box mt-3" data-testid="refund-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="refund-id">
                    REFUND: {lastRefund.refund_id}
                  </span>
                  <span className="status-pill status-pill-online">
                    DISBURSED: ${lastRefund.disbursed_amount.toFixed(2)}
                  </span>
                </div>
                {lastRefund.duplicate_credit && (
                  <div className="alert alert-warning mt-2 text-xs">
                    🚨 DEFECT DETECTED: Duplicate refund payout processed on identical RMA key!
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

/** E-commerce view inside its own error boundary, so a render crash stays in this tab. */
export function EcommerceView(props: { readOnlyDemo?: boolean }) {
  return (
    <ErrorBoundary name="E-commerce">
      <EcommerceViewInner {...props} />
    </ErrorBoundary>
  );
}
