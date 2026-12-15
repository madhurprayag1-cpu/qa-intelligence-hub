import type { CSSProperties, ReactNode } from "react";

/** Placeholder rows shown while a data panel loads (no layout jump, no blank panel). */
export function LoadingSkeleton({
  rows = 3,
  label = "Loading…",
  testId,
}: {
  rows?: number;
  label?: string;
  testId?: string;
}) {
  return (
    <div role="status" aria-live="polite" aria-busy="true" data-testid={testId} className="data-skeleton">
      <span className="sr-only" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", clip: "rect(0 0 0 0)" }}>
        {label}
      </span>
      {Array.from({ length: rows }, (_, i) => (
        <div
          key={i}
          aria-hidden="true"
          style={{
            height: "14px",
            margin: "10px 0",
            width: `${90 - (i % 3) * 15}%`,
            borderRadius: "4px",
            background: "var(--border-subtle)",
            opacity: 0.6,
          }}
        />
      ))}
    </div>
  );
}

/** Error panel for a failed load: says what failed and offers a retry. */
export function LoadError({
  title,
  message,
  onRetry,
  testId,
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  testId?: string;
}) {
  return (
    <div className="alert alert-danger" role="alert" data-testid={testId}>
      <div>
        <strong>{title}</strong>
        <div style={{ fontSize: "13px", marginTop: "4px" }}>{message}</div>
      </div>
      {onRetry && (
        <button
          type="button"
          className="btn btn-secondary"
          style={{ marginLeft: "auto", padding: "4px 10px", fontSize: "12px" }}
          onClick={onRetry}
          data-testid={testId ? `${testId}-retry` : undefined}
        >
          Retry
        </button>
      )}
    </div>
  );
}

/**
 * What a panel shows when it loaded fine but has nothing to list. `inline` is a
 * short line of text; `card` is a centred card, optionally with an action such
 * as "Reset Filters".
 */
export function EmptyState({
  children,
  testId,
  variant = "inline",
  className,
  style,
  action,
}: {
  children: ReactNode;
  testId?: string;
  variant?: "inline" | "card";
  /** Class of the inline text (default: small secondary text). */
  className?: string;
  style?: CSSProperties;
  /** Button or link shown under the message (card variant). */
  action?: ReactNode;
}) {
  if (variant === "card") {
    return (
      <div className="card" style={{ textAlign: "center", padding: "40px", ...style }} data-testid={testId}>
        <p style={{ fontSize: "16px", color: "var(--text-secondary)", marginBottom: "12px" }}>{children}</p>
        {action}
      </div>
    );
  }
  return (
    <p className={className ?? "text-secondary text-sm mt-2"} style={style} data-testid={testId}>
      {children}
    </p>
  );
}

interface AsyncBoundaryProps {
  /** True while the data loads. Checked first. */
  loading: boolean;
  /** Load error message; shown instead of the content. Checked second. */
  error?: string | null;
  /** True when the data loaded but there is nothing to show. Checked third. */
  empty?: boolean;
  loadingLabel?: string;
  loadingRows?: number;
  loadingTestId?: string;
  /** Replaces the default loading skeleton. */
  loadingFallback?: ReactNode;
  errorTitle?: string;
  errorTestId?: string;
  onRetry?: () => void;
  /** Replaces the default error panel. */
  errorFallback?: ReactNode;
  /** Shown when `empty` is true (nothing by default). */
  emptyFallback?: ReactNode;
  /** The loaded content; a function is only called once the data is ready. */
  children: ReactNode | (() => ReactNode);
}

/**
 * One place for the loading / error / empty / ready states of a data panel, so
 * every view shows them the same way: loading wins, then a failed load (never
 * shown as an empty list), then the empty state, then the content.
 */
export function AsyncBoundary({
  loading,
  error,
  empty = false,
  loadingLabel,
  loadingRows,
  loadingTestId,
  loadingFallback,
  errorTitle = "Data unavailable",
  errorTestId,
  onRetry,
  errorFallback,
  emptyFallback = null,
  children,
}: AsyncBoundaryProps) {
  if (loading) {
    return <>{loadingFallback ?? <LoadingSkeleton rows={loadingRows} label={loadingLabel} testId={loadingTestId} />}</>;
  }
  if (error) {
    return <>{errorFallback ?? <LoadError title={errorTitle} message={error} onRetry={onRetry} testId={errorTestId} />}</>;
  }
  if (empty) return <>{emptyFallback}</>;
  return <>{typeof children === "function" ? children() : children}</>;
}
