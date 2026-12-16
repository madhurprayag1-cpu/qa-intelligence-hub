/// <reference types="node" />
import { readFileSync } from "node:fs";
import { expect } from "vitest";

/**
 * Checks for a view whose inline style objects moved to its own CSS file
 * (roadmap P3-1). Read from disk: Vitest turns CSS imports into empty modules.
 */
export function readSource(baseUrl: string, relativePath: string): string {
  // Not `new URL("./x", import.meta.url)` in the caller: Vite rewrites that pattern to a served path.
  return readFileSync(decodeURIComponent(new URL(relativePath, baseUrl).pathname), "utf8");
}

/**
 * Every rule's selectors, comments removed. At-rule preludes such as
 * `@media (max-width: 640px)` are not selectors and are left out; the rules
 * inside them are still listed.
 */
export function cssSelectors(css: string): string[] {
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, "").match(/[^{}]+(?=\{)/g) ?? [];
  return rules
    .filter((rule) => !rule.trim().startsWith("@"))
    .flatMap((rule) => rule.split(","))
    .map((selector) => selector.trim())
    .filter(Boolean);
}

/**
 * The view has no inline style object, its CSS has no hard-coded colour, every
 * rule is scoped under the view's root class, and every `<prefix>-*` class the
 * view uses is defined in its CSS (and the other way round).
 */
export function expectScopedViewStyles({
  source,
  css,
  rootClass,
  prefix,
}: {
  source: string;
  css: string;
  rootClass: string;
  prefix: string;
}): void {
  expect(source).not.toMatch(/style=\{/);
  expect(source).toContain(rootClass);
  for (const text of [source, css]) {
    expect(text).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(text).not.toMatch(/rgba?\(/);
    expect(text).not.toMatch(/hsla?\(/);
  }

  const selectors = cssSelectors(css);
  expect(selectors.length).toBeGreaterThan(0);
  const scoped = new RegExp(`^(\\[data-theme="light"\\] )?\\.${rootClass} \\S`);
  for (const selector of selectors) expect(selector).toMatch(scoped);

  const classPattern = new RegExp(`\\b(${prefix}-[\\w-]*[\\w])`, "g");
  const cssBody = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const defined = new Set(Array.from(cssBody.matchAll(new RegExp(`\\.(${prefix}-[\\w-]+)`, "g")), (m) => m[1]));
  const used = new Set(Array.from(source.matchAll(classPattern), (m) => m[1]));
  expect([...used].filter((cls) => !defined.has(cls))).toEqual([]);
  expect([...defined].filter((cls) => !used.has(cls))).toEqual([]);
}
