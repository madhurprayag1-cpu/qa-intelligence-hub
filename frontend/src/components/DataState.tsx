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
            background: "var(--border-subtle, rgba(127, 127, 127, 0.25))",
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
