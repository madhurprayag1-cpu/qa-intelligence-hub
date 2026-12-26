import { describeResult } from "./evidenceFormat";

/** Badge of a stored result: green for PASS, red for FAIL, amber for anything else. */
export function ResultBadge({
  status,
  className = "",
  testId,
}: {
  status: string | null | undefined;
  className?: string;
  testId?: string;
}) {
  const { label, tone } = describeResult(status);
  return (
    <span className={`badge badge-${tone} ${className}`.trim()} data-testid={testId}>
      {label}
    </span>
  );
}
