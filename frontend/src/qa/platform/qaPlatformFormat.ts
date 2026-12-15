/** A run signal as text. Signals are free-form, so plain values show as-is and a missing one as 0. */
export function signalText(value: unknown): string {
  if (typeof value === "number" || typeof value === "string" || typeof value === "boolean") return String(value);
  return value == null ? "0" : JSON.stringify(value);
}

/**
 * A RAG citation's source. It is the document's own `source` metadata (any JSON
 * a client sent when indexing it), else its document_id: text and numbers show
 * as-is, an empty value shows nothing and anything else as JSON.
 */
export function citationSource(value: unknown): string | number | null {
  if (typeof value === "string" || typeof value === "number") return value;
  if (value == null || typeof value === "boolean") return null;
  return JSON.stringify(value);
}
