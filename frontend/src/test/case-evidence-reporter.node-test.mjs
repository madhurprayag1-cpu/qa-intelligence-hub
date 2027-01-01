import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import CaseEvidenceReporter from './case-evidence-reporter.mjs'

test('records explicit malformed comparison omissions without exposing input values', async () => {
  const root = await mkdtemp(join(tmpdir(), 'qa-vitest-proof-'))
  try {
    const reporter = new CaseEvidenceReporter()
    reporter.onInit({ config: { root } })
    const attempt = { state: 'passed', retryIndex: 0, repeatIndex: 0, duration: 5, startTime: 0, errors: [] }
    const nativeCase = (id, meta) => ({
      id, fullName: id, location: { line: 1, column: 1 }, options: {},
      result: () => ({ state: 'passed', errors: [] }), diagnostic: () => ({ duration: 5 }),
      attempts: () => [attempt], logs: () => [], meta: () => meta,
    })
    const valid = { expected: 12, actual: 12, passed: true, attemptIndex: 0, line: 10, column: 1 }
    const cases = [
      nativeCase('attempted', { qaSyntheticComparisons: [
        valid,
        { ...valid, expected: 'PRIVATE_SENTINEL' },
        { ...valid, passed: undefined },
        { ...valid, attemptIndex: 1 },
        { ...valid, line: null },
        { ...valid, actual: 13 },
        { ...valid, comparison: 'unknown' },
        null,
      ] }),
      nativeCase('bad-container', { qaSyntheticComparisons: 'PRIVATE_SENTINEL' }),
      nativeCase('ordinary', { unrelated: 'PRIVATE_SENTINEL' }),
      nativeCase('empty', { qaSyntheticComparisons: [] }),
      nativeCase('opted-out-shape', { qaSyntheticComparisonGaps: 2 }),
      nativeCase('signed-zero', { qaSyntheticComparisons: [{...valid, actual:-0, expected:-0}] }),
    ]
    await reporter.onTestRunEnd([{ moduleId: join(root, 'src', 'test.ts'), children: { allTests: () => cases } }])
    const raw = await readFile(join(root, 'test-results', 'vitest-case-evidence.json'), 'utf8')
    const byId = Object.fromEntries(JSON.parse(raw).cases.map(row => [row.testId, row]))
    assert.equal(byId.attempted.comparisonEvidenceGaps, 7)
    assert.deepEqual(byId.attempted.syntheticComparisons, [valid])
    assert.equal(byId['bad-container'].comparisonEvidenceGaps, 1)
    assert.deepEqual(byId['bad-container'].syntheticComparisons, [])
    assert.equal(byId.ordinary.comparisonEvidenceGaps, 0)
    assert.equal(byId.empty.comparisonEvidenceGaps, 0)
    assert.equal(byId['opted-out-shape'].comparisonEvidenceGaps, 2)
    assert.equal(byId['signed-zero'].comparisonEvidenceGaps, 1)
    assert.deepEqual(byId['signed-zero'].syntheticComparisons, [])
    assert(!raw.includes('PRIVATE_SENTINEL'))
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})
