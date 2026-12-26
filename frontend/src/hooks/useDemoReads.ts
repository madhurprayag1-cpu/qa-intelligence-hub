import { useCallback, useEffect, useState } from "react";
import { fetchHealth, onHealthAnswer } from "../api";

/**
 * Whether a view may ask for records that the read-only public demo hides:
 * - `checking`: the read-only flag is on, but it is not yet known whether this
 *   is the public demo or the shell is still waiting for /health.
 * - `unknown`: the health check failed. The view asks for none of these
 *   records, says so, and offers a Retry that runs the check again.
 * - `hidden`: /health confirms the read-only public demo; the server answers
 *   404 for these records on purpose, so the view must not ask for them.
 * - `allowed`: ask as usual.
 */
export type DemoReads = "checking" | "unknown" | "hidden" | "allowed";

/** Error text of a view whose records were not requested because the health check failed. */
export const HEALTH_CHECK_FAILED = "The backend did not answer the health check, so these records were not requested.";

/**
 * The shell's read-only flag fails safe: it is also `true` before /health
 * answers and when the backend is down. This hook asks /health itself while the
 * flag is on, so a view says "hidden" only when that is true.
 *
 * After a failed check nothing is asked again on a timer. The view recovers when
 * `recheck` succeeds or when any other /health call does (the shell's, for
 * example). `recheck` returns false, and does nothing, unless the last check failed.
 */
export function useDemoReads(readOnlyDemo: boolean): { demoReads: DemoReads; recheck: () => boolean } {
  const [confirmed, setConfirmed] = useState<DemoReads>("checking");

  const check = useCallback(() => {
    // A good answer arrives through onHealthAnswer below.
    fetchHealth().catch(() => setConfirmed((state) => (state === "checking" ? "unknown" : state)));
  }, []);

  useEffect(() => {
    if (!readOnlyDemo) return;
    const stopListening = onHealthAnswer((health) =>
      setConfirmed(health.public_demo_read_only === true ? "hidden" : "allowed"),
    );
    check();
    return stopListening;
  }, [readOnlyDemo, check]);

  const demoReads = readOnlyDemo ? confirmed : "allowed";
  const recheck = () => {
    if (demoReads !== "unknown") return false;
    setConfirmed("checking");
    check();
    return true;
  };
  return { demoReads, recheck };
}
