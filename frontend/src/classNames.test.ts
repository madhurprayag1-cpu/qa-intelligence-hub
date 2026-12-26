/// <reference types="node" />
import { globSync, readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

// Read from disk: Vitest turns CSS imports (even ?raw) into empty modules.
// A helper, not a literal new URL(...): Vite rewrites literal asset URLs.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
const srcDir = fromHere("./");
const read = (pattern: string) =>
  globSync(pattern, { cwd: srcDir }).map((file) => ({ file, text: readFileSync(`${srcDir}${file}`, "utf8") }));

/** Class names used only as hooks or for a style set elsewhere; they need no rule. */
const HOOKS = new Set([
  "cart-items-table",
  "data-skeleton",
  "ecommerce-view",
  "evidence-body",
  "fintech-view",
  "healthcare-view",
  "is-pass", // the default look; only is-fail has a rule
  "product-card-bottom",
  "product-meta",
  "product-stock",
  "qa-value-metric",
  "run-card-item",
  "sr-only", // DataState.tsx styles it inline
  "status-tabs-group",
  "telecom-view",
]);

/** The source text of each className value: a quoted string or a balanced {...}. */
function classNameValues(source: string): string[] {
  const values: string[] = [];
  for (const match of source.matchAll(/className=(["{])/g)) {
    const start = match.index + match[0].length;
    if (match[1] === '"') {
      values.push(source.slice(start - 1, source.indexOf('"', start) + 1));
      continue;
    }
    let depth = 1;
    let end = start;
    for (; depth > 0 && end < source.length; end++) {
      if (source[end] === "{") depth++;
      else if (source[end] === "}") depth--;
    }
    values.push(source.slice(start, end - 1));
  }
  return values;
}

/** Whole class names written in one className value; names built from a variable are left out. */
function staticClassNames(value: string): string[] {
  const withoutComparisons = value.replace(/[!=]==\s*"[^"]*"/g, "");
  const quoted = [...withoutComparisons.matchAll(/"([^"]*)"/g)].map((match) => match[1] ?? "");
  const template = [...withoutComparisons.matchAll(/`([\s\S]*)`/g)].map((match) =>
    (match[1] ?? "").replace(/\$\{[\s\S]*?\}/g, "\0"),
  );
  return [...quoted, ...template]
    .flatMap((text) => text.split(/\s+/))
    .filter((name) => /^[A-Za-z][\w-]*$/.test(name));
}

describe("class names", () => {
  it("reads quoted, conditional and template class names", () => {
    expect(staticClassNames('"card fade-in"')).toEqual(["card", "fade-in"]);
    expect(staticClassNames('`badge ${status === "PASS" ? "ok" : "bad"} wide alert-${tone}`')).toEqual([
      "ok",
      "bad",
      "badge",
      "wide",
    ]);
  });

  it("every static class name has a CSS rule or is a listed hook", () => {
    const css = read("**/*.css")
      .map(({ text }) => text.replace(/\/\*[\s\S]*?\*\//g, ""))
      .join("\n");
    const rules = new Set([...css.matchAll(/\.([A-Za-z][\w-]*)/g)].map((match) => match[1]));
    const missing = new Set<string>();
    const views = read("**/*.tsx").filter(({ file }) => !file.endsWith(".test.tsx"));
    expect(views.length).toBeGreaterThan(20);
    for (const { file, text } of views) {
      for (const name of classNameValues(text).flatMap(staticClassNames)) {
        if (!rules.has(name) && !HOOKS.has(name)) missing.add(`${name} (${file})`);
      }
    }
    expect([...missing].sort()).toEqual([]);
  });
});

describe("index.css component rules", () => {
  const indexCss = readFileSync(`${srcDir}index.css`, "utf8");

  beforeEach(() => {
    const style = document.createElement("style");
    style.textContent = indexCss;
    document.head.append(style);
  });

  afterEach(() => {
    document.head.replaceChildren();
    document.body.replaceChildren();
  });

  it.each(["btn-primary", "btn-secondary", "btn-success", "btn-danger", "btn-warning"])(
    "a blocked .%s button looks blocked",
    (variant) => {
      const button = document.createElement("button");
      button.className = `btn ${variant}`;
      document.body.append(button);
      expect(getComputedStyle(button).cursor).toBe("pointer");

      button.disabled = true;

      expect(getComputedStyle(button).cursor).toBe("not-allowed");
      expect(getComputedStyle(button).opacity).toBe("0.6");
    },
  );

  it.each(["select", "input", "textarea"])("a switched off %s does not invite a click", (tag) => {
    const field = document.createElement(tag) as HTMLInputElement;
    document.body.append(field);
    expect(getComputedStyle(field).cursor).not.toBe("not-allowed");

    field.disabled = true;

    expect(getComputedStyle(field).cursor).toBe("not-allowed");
  });

  it("the fade-in animation leaves no transform behind, so fixed dialogs inside it stay in place", () => {
    const rule = /\n\.fade-in\s*\{([^}]*)\}/.exec(indexCss)?.[1] ?? "";
    expect(rule).toContain("animation:");
    expect(rule).not.toMatch(/forwards|both|transform/);
  });
});
