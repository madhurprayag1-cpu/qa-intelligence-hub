import { beforeEach, expect, it } from "vitest";
import { jsonResponse, requestJsonBody, stubFetch } from "../test/fetchMock";
import { clearDemo } from "./demoStore";
import { demoCheckout, demoFetchProducts, demoListOrders } from "./ecommerceDemo";
import scenarios from "./ecommerceScenarios.json";

type Obs = Record<string, unknown>;
type Line = { sku: string; quantity: number; price: number };
type Step = { op: string; lines?: Line[]; tier?: string; promo?: string | null };
type Scenario = { name: string; steps: Step[]; expect: Obs[] };

const catalog = scenarios.catalog;
const code = (err: unknown) => (err as { status?: number }).status ?? 0;
const stockOf = async () => Object.fromEntries((await demoFetchProducts()).map((p) => [p.sku, p.stock_quantity]));

/** Runs the scenario on the demo against a fake server and records what the real-API test records. */
async function observe(sc: Scenario): Promise<Obs[]> {
  let step = 0;
  // The fake server: the catalog, and the cart check. It answers the cart check with what the real API answered
  // (stored in the expectations) and with the real API's refusals for an unknown SKU or a wrong price.
  stubFetch((url, init) => {
    if (url.includes("/ecommerce/products")) return jsonResponse(catalog);
    if (url.endsWith("/ecommerce/cart/validate")) {
      const body = requestJsonBody(init) as { items: { sku: string; unit_price: number }[] };
      for (const item of body.items) {
        const product = catalog.find((p) => p.sku === item.sku);
        if (!product) return jsonResponse({ detail: `Product ${item.sku} not found.` }, 404);
        if (Math.round(item.unit_price * 100) !== Math.round(product.price * 100)) return jsonResponse({ detail: "Price mismatch" }, 400);
      }
      const totals = (sc.expect[step] as { validate_totals: unknown }).validate_totals;
      return jsonResponse({ valid: true, items_count: body.items.length, totals, applied_promo: null, stale_cache_drift: false });
    }
    return jsonResponse({ detail: "no" }, 404);
  });
  const out: Obs[] = [];
  const mine: string[] = [];
  for (step = 0; step < sc.steps.length; step++) {
    const s = sc.steps[step]!;
    if (s.op === "checkout") {
      const before = await stockOf();
      const items = s.lines!.map((l) => ({
        sku: l.sku,
        product_name: catalog.find((p) => p.sku === l.sku)?.name ?? "Unknown",
        unit_price: l.price,
        quantity: l.quantity,
      }));
      try {
        const r = await demoCheckout({ items, shipping_tier: s.tier, ...(s.promo ? { promo_code: s.promo } : {}) });
        mine.push(r.order_id);
        const after = await stockOf();
        const moved = Object.fromEntries(Object.keys(before).sort().filter((k) => before[k] !== after[k]).map((k) => [k, before[k]! - after[k]!]));
        out.push({ op: "checkout", code: 201, status: r.status, total_amount: r.total_amount, validate_totals: (sc.expect[step] as { validate_totals: unknown }).validate_totals, stock_moved: moved });
      } catch (err) {
        const after = await stockOf();
        const moved = Object.fromEntries(Object.keys(before).sort().filter((k) => before[k] !== after[k]).map((k) => [k, before[k]! - after[k]!]));
        out.push({ op: "checkout", code: code(err), stock_moved: moved });
      }
    } else {
      const rows = demoListOrders().filter((o) => mine.includes(o.order_id));
      out.push({
        op: "orders",
        newest_first: rows.map((o) => mine.indexOf(o.order_id)),
        totals: rows.map((o) => o.total_amount),
        statuses: [...new Set(rows.map((o) => o.status))].sort(),
        lines: rows.map((o) => o.items.map((i) => [i.sku, i.quantity])),
      });
    }
  }
  return out;
}

beforeEach(() => clearDemo("ecommerce"));

for (const sc of scenarios.scenarios as unknown as Scenario[]) {
  it(`demo gives the real API's answers: ${sc.name}`, async () => {
    expect(await observe(sc)).toEqual(sc.expect);
  });
}

it("the catalog shows the stock left after this tab's orders, and in-stock filtering follows it", async () => {
  stubFetch((url) => (url.includes("/ecommerce/products") ? jsonResponse([{ ...catalog[0]!, stock_quantity: 2 }]) : jsonResponse({ detail: "no" }, 404)));
  expect((await demoFetchProducts())[0]!.stock_quantity).toBe(2);
  localStorage.clear();
  sessionStorage.setItem("qahub.demo.ecommerce", JSON.stringify({ orders: [], sold: { [catalog[0]!.sku]: 2 } }));
  expect((await demoFetchProducts())[0]!.stock_quantity).toBe(0);
  expect(await demoFetchProducts(undefined, true)).toEqual([]);
});
