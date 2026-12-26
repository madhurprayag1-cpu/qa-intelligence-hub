import type { ApiSchema } from "../apiContract";
import type { EcommerceProduct } from "../types";
import { EmptyState, LoadError, LoadingSkeleton } from "./DataState";

/** One label per category of the API contract; a missing or unknown one fails the type check. */
const CATEGORY_LABELS: Record<ApiSchema<"ProductCategory">, string> = {
  ELECTRONICS: "Electronics",
  APPAREL: "Apparel",
  HOME_GOODS: "Home Goods",
  BOOKS: "Books",
  BEAUTY: "Beauty",
};

interface EcommerceCatalogViewProps {
  products: EcommerceProduct[];
  selectedCategory: string;
  inStockOnly: boolean;
  productsLoading: boolean;
  productsError: string | null;
  onCategoryChange: (category: string) => void;
  onStockOnlyChange: (stockOnly: boolean) => void;
  onRetry: () => void;
  onAddToCart: (product: EcommerceProduct) => void;
}

export function EcommerceCatalogView({
  products,
  selectedCategory,
  inStockOnly,
  productsLoading,
  productsError,
  onCategoryChange,
  onStockOnlyChange,
  onRetry,
  onAddToCart,
}: EcommerceCatalogViewProps) {
  return (
    <section className="form-card" data-testid="catalog-section">
      <div className="card-header-styled">
        <span className="step-num">1</span>
        <div>
          <h3>Product Catalog & Inventory</h3>
          <p className="subtext">Browse synthetic retail products with live inventory quantities</p>
        </div>
      </div>

      <div className="catalog-filters mt-2">
        <select
          aria-label="Filter by category"
          value={selectedCategory}
          onChange={(e) => onCategoryChange(e.target.value)}
          data-testid="select-product-category"
        >
          <option value="">All Categories</option>
          {Object.entries(CATEGORY_LABELS).map(([category, label]) => (
            <option key={category} value={category}>
              {label}
            </option>
          ))}
        </select>
        <label className="checkbox-label text-sm">
          <input
            type="checkbox"
            checked={inStockOnly}
            onChange={(e) => onStockOnlyChange(e.target.checked)}
            data-testid="checkbox-in-stock-only"
          />
          In Stock Only
        </label>
      </div>

      {productsLoading && products.length === 0 && (
        <LoadingSkeleton rows={3} label="Loading products…" testId="products-loading" />
      )}
      {productsError && (
        <LoadError
          title="Products unavailable"
          message={productsError}
          onRetry={onRetry}
          testId="products-load-error"
        />
      )}
      {!productsLoading && !productsError && products.length === 0 && (
        <EmptyState testId="products-empty">No products match these filters.</EmptyState>
      )}
      <div className="product-cards-grid mt-3" data-testid="product-list">
        {products.map((prod) => (
          <div key={prod.sku} className="product-card" data-testid={`product-card-${prod.sku}`}>
            <div className="product-card-top">
              <strong className="product-title">{prod.name}</strong>
              <span className="status-badge badge-active">{prod.category}</span>
            </div>
            <div className="product-meta text-sm text-secondary">
              SKU: <code>{prod.sku}</code>
            </div>
            <div className="product-card-bottom mt-2">
              <div className="product-price">${prod.price.toFixed(2)}</div>
              <div className="product-stock text-sm">
                {prod.stock_quantity > 0 ? (
                  <span style={{ color: "var(--success-text)" }}>● {prod.stock_quantity} in stock</span>
                ) : (
                  <span style={{ color: "var(--danger-strong-text)" }}>● Out of stock</span>
                )}
              </div>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm btn-block mt-2"
              onClick={() => onAddToCart(prod)}
              disabled={prod.stock_quantity <= 0}
              data-testid={`add-to-cart-${prod.sku}`}
            >
              🛒 Add to Cart
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}
