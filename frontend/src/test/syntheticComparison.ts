import type { TestContext } from 'vitest'

/**
 * Explicit opt-in for non-sensitive synthetic fixtures only.
 * Never call with user, customer, production, identifier or credential values.
 * Records one comparison, not proof of completeness of an individual test.
 */
export type SyntheticScalar = number | boolean
interface SyntheticComparison {
  expected: SyntheticScalar
  actual: SyntheticScalar
  passed: boolean
  attemptIndex: number | null
  line: number | null
  column: number | null
}
type EvidenceMeta = { qaSyntheticComparisons?: SyntheticComparison[], qaSyntheticComparisonGaps?: number }

function markGap(ctx: TestContext): void {
  const meta = ctx.task.meta as EvidenceMeta
  meta.qaSyntheticComparisonGaps = (meta.qaSyntheticComparisonGaps ?? 0) + 1
}

function isSyntheticScalar(value: unknown): value is SyntheticScalar {
  return typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= 1_000_000 && !Object.is(value, -0))
}

function callerLocation(filepath: string) {
  // Read only the caller frame in the current test file. Do not retain stacks.
  const escaped = filepath.replaceAll('\\', '/').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const pattern = new RegExp(escaped + ':(\\d+):(\\d+)')
  const match = new Error().stack?.replaceAll('\\', '/').match(pattern)
  return { line: match ? Number(match[1]) : null, column: match ? Number(match[2]) : null }
}

/**
 * Execute the ordinary native toBe assertion once for an explicitly synthetic
 * test. Capture only the approved scalar shapes. Unsupported values retain
 * their original matcher result and produce a sanitized evidence-gap count.
 */
export function recordNativeSyntheticEqual(ctx: TestContext, actual: unknown, expected: unknown): void {
  const attemptIndex = ctx.task.result?.attempts?.length ?? null
  const location = callerLocation(ctx.task.file.filepath)
  let passed = false
  try {
    ctx.expect(actual).toBe(expected)
    passed = true
  } finally {
    if (isSyntheticScalar(actual) && isSyntheticScalar(expected)) {
      const meta = ctx.task.meta as EvidenceMeta
      const comparisons = meta.qaSyntheticComparisons ??= []
      comparisons.push({ expected, actual, passed, attemptIndex, ...location })
    } else {
      markGap(ctx)
    }
  }
}

export function assertSyntheticEqual(ctx: TestContext, actual: SyntheticScalar, expected: SyntheticScalar): void {
  if (!isSyntheticScalar(actual) || !isSyntheticScalar(expected)) {
    markGap(ctx)
    throw new TypeError('Synthetic proof requires a boolean or finite bounded numeric scalar')
  }
  recordNativeSyntheticEqual(ctx, actual, expected)
}
