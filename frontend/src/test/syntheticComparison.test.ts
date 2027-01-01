import { test, expect } from 'vitest'
import { assertSyntheticEqual } from './syntheticComparison'

test('synthetic comparison records real numeric and boolean assertion results', (ctx) => {
  assertSyntheticEqual(ctx, 12, 12)
  assertSyntheticEqual(ctx, true, true)
  expect(() => assertSyntheticEqual(ctx, 'private' as unknown as number, 1)).toThrow(TypeError)
})

test('synthetic comparison native failure control', (ctx) => {
  // Intentionally fail only the explicitly selected negative-control invocation.
  const actual = process.env.QA_SYNTHETIC_NEGATIVE_CONTROL === '1' ? 13 : 12
  assertSyntheticEqual(ctx, actual, 12)
})
