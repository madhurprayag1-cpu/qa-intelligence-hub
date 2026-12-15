/// <reference types="node" />
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Roadmap P3-8: no dead exports in the API client and no unused starter assets.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);

function sourcesUnder(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return (readdirSync(dir, { recursive: true }) as string[])
    .filter((file) => /\.(ts|tsx)$/.test(file))
    .filter((file) => !file.split(/[\\/]/).some((part) => part === "node_modules" || part === "generated"))
    .map((file) => readFileSync(`${dir}/${file}`, "utf8"));
}

// A compile-time check: `tsc -b` fails if a hand-written type drifts from the contract. Nothing imports it.
const COMPILE_TIME_ONLY = new Set(["ContractChecks"]);

/** Escapes every regular-expression metacharacter (backslash included) in an identifier. */
function escapeRegExp(text: string): string {
  return text.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
}

describe("api.ts exports", () => {
  const apiSource = readFileSync(fromHere("./api.ts"), "utf8");
  const exported = Array.from(
    apiSource.matchAll(/^export (?:async )?(?:function|const|let|type|interface|class|enum) ([A-Za-z_$][\w$]*)/gm),
    (m) => m[1] ?? "",
  );
  const otherSources = [
    ...sourcesUnder(fromHere("./")).filter((source) => source !== apiSource),
    ...sourcesUnder(fromHere("../../tests/ui")),
  ].join("\n");

  it("finds the exports and the other sources", () => {
    expect(exported.length).toBeGreaterThan(50);
    expect(otherSources.length).toBeGreaterThan(apiSource.length);
  });

  it("exports only what another frontend file or a UI test uses", () => {
    const unused = exported.filter(
      (name) => !COMPILE_TIME_ONLY.has(name) && !new RegExp(`\\b${escapeRegExp(name)}\\b`).test(otherSources),
    );
    expect(unused).toEqual([]);
  });
});

describe("public assets", () => {
  it("no longer ships the unused Vite starter icon sprite", () => {
    expect(existsSync(fromHere("../public/icons.svg"))).toBe(false);
    expect(existsSync(fromHere("../public/favicon.svg"))).toBe(true);
  });
});
