import { vi } from "vitest";

/** Builds a real Fetch API Response carrying a JSON body. */
export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Builds a Response whose body is not JSON (e.g. an SPA index.html fallback). */
export function textResponse(body: string, status = 200): Response {
  return new Response(body, { status, headers: { "Content-Type": "text/html" } });
}

/** Replaces global fetch with a mock; unstubGlobals restores it after each test. */
export function stubFetch(
  impl: (url: string, init?: RequestInit) => Response | Promise<Response>,
) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => impl(String(input), init));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** Reads a request header regardless of how the caller shaped `init.headers`. */
export function requestHeader(init: RequestInit | undefined, name: string): string | null {
  return new Headers(init?.headers).get(name);
}
