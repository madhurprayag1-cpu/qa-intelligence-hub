/// <reference types="node" />
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { describe, expect, it } from "vitest";
import { at } from "./test/at";

// Read from disk (not a ?raw import): vercel.json sits outside the Vite root.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
const indexHtml = readFileSync(fromHere("../index.html"), "utf8");
const vercelJson = readFileSync(fromHere("../../vercel.json"), "utf8");

// The inline script in index.html sets data-theme before React renders, so the
// page never flashes the wrong theme. It must pick the same theme as App.tsx
// (saved toggle first, then the OS colour scheme, else dark), and its exact
// bytes must be allowed by hash in the CSP script-src in the root vercel.json.

function inlineScripts(): string[] {
  // Parse the HTML rather than match tags with a regex: inline scripts are those without src.
  const doc = new DOMParser().parseFromString(indexHtml, "text/html");
  return [...doc.querySelectorAll("script:not([src])")].map((el) => el.textContent ?? "");
}

function cspScriptSrc(): string[] {
  const config = JSON.parse(vercelJson) as {
    headers: { source: string; headers: { key: string; value: string }[] }[];
  };
  const values = config.headers.flatMap((block) => block.headers).filter((h) => h.key.startsWith("Content-Security-Policy"));
  return values.flatMap((h) => {
    const directive = h.value
      .split(";")
      .map((part) => part.trim().split(/\s+/))
      .find((tokens) => tokens[0] === "script-src");
    return directive ? directive.slice(1) : [];
  });
}

function runThemeScript(saved: string | null, prefersLight: boolean | null, storageThrows = false): string | null {
  const body = at(inlineScripts(), 0);
  let theme: string | null = null;
  const document = {
    documentElement: {
      setAttribute: (name: string, value: string) => {
        if (name === "data-theme") theme = value;
      },
    },
  };
  const localStorage = {
    getItem: (key: string) => {
      if (storageThrows) throw new Error("storage blocked");
      return key === "qa_hub_theme" ? saved : null;
    },
  };
  const window =
    prefersLight === null
      ? {}
      : { matchMedia: (query: string) => ({ matches: query === "(prefers-color-scheme: light)" && prefersLight }) };
  // Run the real script bytes with only these three globals in scope.
  runInNewContext(body, { window, localStorage, document });
  return theme;
}

describe("index.html theme bootstrap script", () => {
  it("is a single inline script whose sha256 is allowed by the CSP script-src", () => {
    const scripts = inlineScripts();
    expect(scripts).toHaveLength(1);
    const digest = createHash("sha256").update(at(scripts, 0), "utf8").digest("base64");
    const sources = cspScriptSrc();
    expect(sources.length).toBeGreaterThan(0);
    expect(sources).toContain(`'sha256-${digest}'`);
  });

  it("uses the saved toggle choice first", () => {
    expect(runThemeScript("light", false)).toBe("light");
    expect(runThemeScript("dark", true)).toBe("dark");
  });

  it("follows the OS colour scheme when nothing is saved", () => {
    expect(runThemeScript(null, true)).toBe("light");
    expect(runThemeScript(null, false)).toBe("dark");
    expect(runThemeScript("bogus", true)).toBe("light");
  });

  it("falls back to dark without matchMedia, and still reads the OS scheme when storage is blocked", () => {
    expect(runThemeScript(null, null)).toBe("dark");
    expect(runThemeScript(null, false, true)).toBe("dark");
    expect(runThemeScript(null, true, true)).toBe("light");
  });
});
