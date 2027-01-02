import type { QATestItem } from "../api";
import "./TestTrendArrow.css";

type Trend = NonNullable<QATestItem["trend"]>;

const GLYPH: Record<Trend["direction"], string> = { UP: "↑", RIGHT: "→", DOWN: "↓" };
const WORD: Record<Trend["direction"], string> = { UP: "Passing", RIGHT: "Mixed", DOWN: "Failing" };

interface TestTrendArrowProps {
  trend: QATestItem["trend"];
  testId: string;
  /** Opens this test's history. The click never reaches the row. */
  onOpen: (opener: HTMLElement) => void;
}

/**
 * Trend over the newest recorded runs: up when all passed, right when mixed, down when all failed.
 * Not colour only: the arrow has a text label, a count and an accessible name.
 */
export function TestTrendArrow({ trend, testId, onOpen }: TestTrendArrowProps) {
  if (!trend) return null;
  const count = `${trend.direction === "DOWN" ? trend.failed : trend.passed}/${trend.runs_recorded}`;
  return (
    <button
      type="button"
      className={`tx-trend tx-trend-${trend.direction.toLowerCase()}`}
      data-testid={`test-trend-${testId}`}
      aria-label={`${trend.label}. Open history.`}
      title={trend.label}
      onClick={(event) => {
        event.stopPropagation();
        onOpen(event.currentTarget);
      }}
      onKeyDown={(event) => event.stopPropagation()}
    >
      <span aria-hidden="true">{GLYPH[trend.direction]}</span>{" "}
      <span>{WORD[trend.direction]} {trend.direction === "RIGHT" ? `${trend.passed}/${trend.runs_recorded}` : count}</span>
    </button>
  );
}
