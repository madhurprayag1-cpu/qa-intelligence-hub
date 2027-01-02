import { ApiError, fetchEcommerceProducts, validateEcommerceCart } from "../api";
import type { CartLine, EcommerceOrder } from "../api";
import { loadDemo, saveDemo } from "./demoStore";

/**
 * Browser-only E-commerce demo for the read-only public site: the main journey
 * (put products in the cart, check out, see the order and the stock drop) on a
 * tab-only copy. Prices, promos, shipping and tax are NOT copied here: the
 * server's stateless cart check (which the public site allows) works them out,
 * and checkout uses its totals. Only what checkout adds is kept in the tab:
 * the order list and the stock sold. Rules mirror routers/ecommerce.py;
 * tests/api/test_demo_ecommerce_parity.py compares them with the real API.
 * Order status changes and refunds stay off in the demo.
 */

const KEY = "ecommerce";
const SHIPPING_TIERS = ["STANDARD", "EXPEDITED", "OVERNIGHT", "FREE"];

interface Store {
  orders: EcommerceOrder[]; // oldest first
  sold: Record<string, number>;
}
const empty = (): Store => ({ orders: [], sold: {} });
const read = () => loadDemo<Store>(KEY, empty);
const write = (s: Store) => saveDemo(KEY, s);

const bad = (message: string, status = 422) => new ApiError("http", message, { status, detail: message });
const hex = (bytes: number) => Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();

type Products = Awaited<ReturnType<typeof fetchEcommerceProducts>>;

/** Every catalog product, page by page (the server lists at most 200 at a time). */
async function fetchWholeCatalog(): Promise<Products> {
  const all: Products = [];
  for (let offset = 0; ; offset += 200) {
    const page = await fetchEcommerceProducts(undefined, false, { limit: 200, offset });
    all.push(...page);
    if (page.length < 200) return all;
  }
}

/** The catalog with what this tab has bought taken off the stock. */
export async function demoFetchProducts(category?: string, inStockOnly = false, options: { signal?: AbortSignal } = {}): Promise<Products> {
  const list = await fetchEcommerceProducts(category, false, options);
  const { sold } = read();
  const adjusted = list.map((p) => ({ ...p, stock_quantity: Math.max(0, p.stock_quantity - (sold[p.sku] ?? 0)) }));
  return inStockOnly ? adjusted.filter((p) => p.stock_quantity > 0) : adjusted;
}

export interface DemoCheckoutPayload {
  items: CartLine[];
  shipping_tier?: string;
  promo_code?: string;
}

export async function demoCheckout(payload: DemoCheckoutPayload): Promise<{
  order_id: string;
  status: string;
  total_amount: number;
  payment_authorized: boolean;
  defect_injected: null;
}> {
  const items = payload.items ?? [];
  if (items.length === 0) throw bad("items: List should have at least 1 item after validation, not 0");
  if (payload.shipping_tier !== undefined && !SHIPPING_TIERS.includes(payload.shipping_tier)) {
    throw bad("shipping_tier: Input should be 'STANDARD', 'EXPEDITED', 'OVERNIGHT' or 'FREE'");
  }
  for (const item of items) {
    if (!Number.isInteger(item.quantity) || item.quantity < 1 || item.quantity > 99) {
      throw bad("items.quantity: Input should be between 1 and 99");
    }
  }
  // The server checks each SKU and price, and works out subtotal, discount, shipping, tax and total.
  const checked = await validateEcommerceCart({ items, shipping_tier: payload.shipping_tier, promo_code: payload.promo_code });
  const catalog = await fetchWholeCatalog();
  const s = read();
  for (const item of [...items].sort((a, b) => (a.sku < b.sku ? -1 : a.sku > b.sku ? 1 : 0))) {
    const product = catalog.find((p) => p.sku === item.sku);
    const available = Math.max(0, (product?.stock_quantity ?? 0) - (s.sold[item.sku] ?? 0));
    if (available < item.quantity) {
      throw bad(`Insufficient inventory for ${item.sku}: requested ${item.quantity}, available ${available}`, 409);
    }
  }
  for (const item of items) s.sold[item.sku] = (s.sold[item.sku] ?? 0) + item.quantity;
  const order: EcommerceOrder = {
    order_id: `ORD-EC-${hex(6)}`,
    status: "PAYMENT_AUTHORIZED",
    total_amount: checked.totals.total_amount,
    items: items.map((i) => ({ sku: i.sku, product_name: i.product_name, unit_price: i.unit_price, quantity: i.quantity })),
    owner_user_id: null,
    created_at: new Date().toISOString(),
  };
  s.orders.push(order);
  write(s);
  return { order_id: order.order_id, status: order.status, total_amount: order.total_amount, payment_authorized: true, defect_injected: null };
}

/** Newest first, like GET /ecommerce/orders. */
export function demoListOrders(): EcommerceOrder[] {
  return [...read().orders].reverse();
}
