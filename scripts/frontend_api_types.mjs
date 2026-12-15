#!/usr/bin/env node
// Generates or checks frontend/src/generated/api-types.ts, the TypeScript types
// of the backend API, from the committed OpenAPI snapshot
// .qa/openapi-baseline.json (kept current by tests/contract/test_openapi_baseline.py).
//
//   node scripts/frontend_api_types.mjs --write   regenerate the file
//   node scripts/frontend_api_types.mjs --check   fail if the committed file is stale
//
// From frontend/: `npm run gen:api` and `npm run check:api`.
// Needs `npm ci` in frontend/ first (openapi-typescript is a pinned dev dependency).
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const frontendDir = path.join(repoRoot, "frontend");
const specPath = path.join(repoRoot, ".qa", "openapi-baseline.json");
const outputPath = path.join(frontendDir, "src", "generated", "api-types.ts");
const cliPath = path.join(frontendDir, "node_modules", "openapi-typescript", "bin", "cli.js");

function generate(target) {
  if (!existsSync(cliPath)) {
    console.error("openapi-typescript is not installed: run `npm ci` in frontend/ first.");
    process.exit(2);
  }
  execFileSync(process.execPath, [cliPath, specPath, "--output", target], {
    cwd: frontendDir,
    stdio: ["ignore", "ignore", "inherit"],
  });
}

function firstDifference(expected, actual) {
  const a = expected.split("\n");
  const b = actual.split("\n");
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    if (a[i] !== b[i]) {
      return `line ${i + 1}:\n  generated: ${JSON.stringify(a[i] ?? "<end of file>")}\n  committed: ${JSON.stringify(b[i] ?? "<end of file>")}`;
    }
  }
  return "(no line differs)";
}

const mode = process.argv[2];
const relOutput = path.relative(repoRoot, outputPath);

if (mode === "--write") {
  generate(outputPath);
  console.log(`Wrote ${relOutput} from .qa/openapi-baseline.json`);
} else if (mode === "--check") {
  const tmpDir = mkdtempSync(path.join(tmpdir(), "api-types-"));
  try {
    const fresh = path.join(tmpDir, "api-types.ts");
    generate(fresh);
    const expected = readFileSync(fresh, "utf8");
    const actual = existsSync(outputPath) ? readFileSync(outputPath, "utf8") : "";
    if (expected !== actual) {
      console.error(
        `${relOutput} is out of date with .qa/openapi-baseline.json.\n` +
          "The backend API contract changed. Regenerate the frontend types and commit them:\n" +
          "  cd frontend && npm run gen:api\n" +
          "then fix any TypeScript errors `npm run build` reports.\n" +
          `First difference at ${firstDifference(expected, actual)}`,
      );
      process.exit(1);
    }
    console.log(`${relOutput} matches .qa/openapi-baseline.json`);
  } finally {
    rmSync(tmpDir, { recursive: true, force: true });
  }
} else {
  console.error("Usage: node scripts/frontend_api_types.mjs --write | --check");
  process.exit(2);
}
