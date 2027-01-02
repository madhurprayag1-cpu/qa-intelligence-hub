/**
 * Tab-only storage for the browser-side demo of the read-only public site.
 * One JSON document per domain in sessionStorage (gone when the tab closes),
 * with an in-memory copy when storage is blocked. Nothing here is sent anywhere.
 */
const PREFIX = "qahub.demo.";

const memory = new Map<string, unknown>();

export function loadDemo<T>(name: string, empty: () => T): T {
  try {
    const raw = window.sessionStorage.getItem(PREFIX + name);
    if (raw) return JSON.parse(raw) as T;
    return empty();
  } catch {
    return (memory.get(name) as T | undefined) ?? empty();
  }
}

export function saveDemo<T>(name: string, value: T): void {
  memory.set(name, value);
  try {
    window.sessionStorage.setItem(PREFIX + name, JSON.stringify(value));
  } catch {
    // Storage blocked: the in-memory copy serves this page load.
  }
}

export function clearDemo(name: string): void {
  memory.delete(name);
  try {
    window.sessionStorage.removeItem(PREFIX + name);
  } catch {
    // Nothing stored.
  }
}

/** Half-up rounding to 2 decimals, like the backend's Decimal quantize(ROUND_HALF_UP). */
export function roundHalfUp2(value: number): number {
  const sign = value < 0 ? -1 : 1;
  return (sign * Math.round(Number(Math.abs(value).toFixed(9)) * 100)) / 100;
}
