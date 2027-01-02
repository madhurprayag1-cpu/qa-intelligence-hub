import { fetchEcommerceOrders, fetchEcommerceProducts, processEcommerceCheckout } from "../api";
import { demoCheckout, demoFetchProducts, demoListOrders } from "./ecommerceDemo";

/** The E-commerce catalog, checkout and order calls the view makes: the real API on a normal site. */
export const REAL_ECOMMERCE_API = {
  fetchEcommerceProducts,
  processEcommerceCheckout,
  fetchEcommerceOrders,
};

// The demo answers have the same fields as the server's; optional ones are typed loosely on the client.
const later = <T>(run: () => unknown) => Promise.resolve().then(run) as Promise<T>;

/** The same calls answered from the tab-only demo copy, for the read-only public site. Defect switches are ignored. */
export const DEMO_ECOMMERCE_API: typeof REAL_ECOMMERCE_API = {
  fetchEcommerceProducts: (category, inStockOnly, options) => demoFetchProducts(category, inStockOnly, options),
  processEcommerceCheckout: (payload) => demoCheckout(payload) as never,
  fetchEcommerceOrders: () => later(() => demoListOrders()),
};
