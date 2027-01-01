/**
 * Explicit opt-in for synthetic, non-sensitive numeric/boolean equality only.
 * This is native Playwright expect, not an AI judgment or general assertion capture.
 * Never use for real customer identifiers, financial data, credentials or production values.
 */
import { expect, test } from '@playwright/test';
import { relative, sep } from 'node:path';

const name = 'qa-synthetic-equality-v1';
const contentType = 'application/vnd.qa.synthetic-equality+json';
type Scalar = number | boolean;

function allowed(value: unknown): value is Scalar {
  return typeof value === 'boolean' ||
    typeof value === 'number' && Number.isSafeInteger(value) && Math.abs(value) <= 1_000_000 && !Object.is(value, -0);
}

function callerSource() {
  // Stack is not emitted. Keep only the first repository-relative test frame.
  for (const frame of (new Error().stack ?? '').split('\n').slice(1)) {
    const match = /(?:\(|\s)((?:\/|[A-Za-z]:[\\/])[^()]+):(\d+):(\d+)\)?$/.exec(frame);
    if (!match) continue;
    const file = relative(process.cwd(), match[1]).split(sep).join('/');
    if (!/^tests\/ui\/[\w./-]+\.[cm]?tsx?$/.test(file) ||
        file.split('/').includes('..') || file.endsWith('/syntheticEquality.ts')) continue;
    return {file, line: Number(match[2]), column: Number(match[3])};
  }
  return null;
}

type Source = NonNullable<ReturnType<typeof callerSource>>;

async function recordEquality(actual: Scalar, expected: Scalar, source: Source): Promise<void> {
  await test.step('synthetic-equality', async () => {
    let assertionError: unknown;
    let failed = false;
    try {
      expect(actual).toBe(expected);
    } catch (error) {
      failed = true;
      assertionError = error;
    }
    try {
      await test.info().attach(name, {
        contentType,
        body: Buffer.from(JSON.stringify({
          schema_version: 1, kind: 'synthetic_equality', matcher: 'toBe',
          actual, expected, outcome: failed ? 'failed' : 'passed', source,
        })),
      });
    } catch (error) {
      if (!failed) throw error;
      // A missing attachment must not replace a genuine assertion failure.
    }
    if (failed) throw assertionError;
  });
}

export async function expectSyntheticEqual(actual: Scalar, expected: Scalar): Promise<void> {
  if (!allowed(actual) || !allowed(expected) || typeof actual !== typeof expected) {
    await test.step('synthetic-equality', async () => {
      throw new TypeError('Synthetic evidence accepts same-type booleans or bounded safe integers only');
    });
    return;
  }
  const source = callerSource();
  if (!source) {
    await test.step('synthetic-equality', async () => { throw new Error('Synthetic evidence source unavailable'); });
    return;
  }
  await recordEquality(actual, expected, source);
}

/**
 * Preserve one native hard .toBe assertion for existing synthetic test values.
 * Unexpected runtime types or inaccessible source still run the native matcher;
 * no unsupported operand is recorded or coerced; the named wrapper records a gap.
 */
export async function recordNativeSyntheticEqual(actual: unknown, expected: Scalar): Promise<void> {
  const source = callerSource();
  if (!source || !allowed(actual) || !allowed(expected) || typeof actual !== typeof expected) {
    await test.step('synthetic-equality', async () => { expect(actual).toBe(expected); });
    return;
  }
  await recordEquality(actual, expected, source);
}

export const syntheticEqualityAttachment = { name, contentType };
