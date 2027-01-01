import { test, expect } from 'vitest'
import { assertSyntheticEqual, recordNativeSyntheticEqual } from './syntheticComparison'

test('synthetic comparison records real numeric and boolean assertion results', (ctx) => {
  assertSyntheticEqual(ctx, 12, 12)
  assertSyntheticEqual(ctx, true, true)
  expect(() => assertSyntheticEqual(ctx, 'private' as unknown as number, 1)).toThrow(TypeError)

  let evaluations = 0
  const readActual = () => { evaluations += 1; return 12 }
  recordNativeSyntheticEqual(ctx, readActual(), 12)
  expect(evaluations).toBe(1)
  recordNativeSyntheticEqual(ctx, true, true)
  const meta = ctx.task.meta as { qaSyntheticComparisons?: unknown[], qaSyntheticComparisonGaps?: number }
  expect(meta.qaSyntheticComparisons).toHaveLength(4)
  expect(meta.qaSyntheticComparisons?.slice(-2)).toMatchObject([
    { actual: 12, expected: 12, passed: true },
    { actual: true, expected: true, passed: true },
  ])

  // Unsupported values retain the ordinary assertion outcome but never enter evidence.
  recordNativeSyntheticEqual(ctx, 'synthetic-text', 'synthetic-text')
  expect(() => recordNativeSyntheticEqual(ctx, 'synthetic-text', 12)).toThrow(/expected/i)
  recordNativeSyntheticEqual(ctx, -0, -0)
  expect(meta.qaSyntheticComparisons).toHaveLength(4)
  expect(meta.qaSyntheticComparisonGaps).toBe(4)
})

test('synthetic comparison native failure control', (ctx) => {
  // Intentionally fail only the explicitly selected negative-control invocation.
  const actual = process.env.QA_SYNTHETIC_NEGATIVE_CONTROL === '1' ? 13 : 12
  recordNativeSyntheticEqual(ctx, actual, 12)
})
