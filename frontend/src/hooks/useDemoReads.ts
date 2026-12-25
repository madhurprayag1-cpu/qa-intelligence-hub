import { useEffect, useState } from "react";
import { fetchHealth } from "../api";

/**
 * Whether a view may ask for records that the read-only public demo hides:
 * - `checking`: the read-only flag is on, but it is not yet known whether this
 *   is the public demo or the shell is still waiting for /health.
 * - `hidden`: /health confirms the read-only public demo; the server answers
 *   404 for these records on purpose, so the view must not ask for them.
 * - `allowed`: ask as usual.
 */
export type DemoReads = "checking" | "hidden" | "allowed";

/**
 * The shell's read-only flag fails safe: it is also `true` before /health
 * answers and when the backend is down. This hook asks /health itself while the
 * flag is on, so a view says "hidden" only when that is true. When /health
 * fails, the view loads as usual and shows its normal error with a Retry.
 */
export function useDemoReads(readOnlyDemo: boolean): DemoReads {
  const [confirmed, setConfirmed] = useState<DemoReads>("checking");

  useEffect(() => {
    if (!readOnlyDemo) return;
    let active = true;
    fetchHealth().then(
      (health) => active && setConfirmed(health.public_demo_read_only === true ? "hidden" : "allowed"),
      () => active && setConfirmed("allowed"),
    );
    return () => {
      active = false;
    };
  }, [readOnlyDemo]);

  return readOnlyDemo ? confirmed : "allowed";
}
