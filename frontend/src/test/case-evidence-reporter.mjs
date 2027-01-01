import { mkdir, writeFile, rename } from 'node:fs/promises'
import { dirname, relative, resolve } from 'node:path'
const slash = p => p.replaceAll('\\', '/')
const number = n => Number.isFinite(n) ? n : null
const value = input => typeof input === 'string' ? { bytes: Buffer.byteLength(input), redacted: true } : typeof input === 'number' && Number.isFinite(input) ? { redacted: true, type: 'number' } : typeof input === 'boolean' ? { value: input } : null
const errors = es => (es ?? []).map(e => ({ expected: value(e.expected), actual: value(e.actual), messageBytes: typeof e.message === 'string' ? Buffer.byteLength(e.message) : null }))
// Only explicit synthetic helper metadata; do not expose arbitrary task metadata.
const safeScalar = x => typeof x === 'boolean' || (typeof x === 'number' && Number.isFinite(x) && Math.abs(x) <= 1_000_000 && !Object.is(x, -0))
const positiveInteger = x => Number.isInteger(x) && x > 0
const comparisons = (meta, attempts) => {
  const values = []
  let gaps = 0
  // Only the explicit helper metadata counts as an attempted comparison.
  // Malformed attempts are counted, never copied or silently discarded.
  if (!meta) return { values, gaps }
  if (Object.hasOwn(meta, 'qaSyntheticComparisonGaps')) {
    const reported = meta.qaSyntheticComparisonGaps
    gaps = Number.isSafeInteger(reported) && reported >= 0 ? reported : 1
  }
  if (!Object.hasOwn(meta, 'qaSyntheticComparisons')) return { values, gaps }
  if (!Array.isArray(meta.qaSyntheticComparisons)) return { values, gaps: gaps + 1 }
  for (const c of meta.qaSyntheticComparisons) {
    if (!c || typeof c !== 'object' || Object.keys(c).sort().join(',') !== 'actual,attemptIndex,column,expected,line,passed' ||
        !safeScalar(c.expected) || !safeScalar(c.actual) || typeof c.passed !== 'boolean' ||
        c.passed !== Object.is(c.actual, c.expected) ||
        !Number.isInteger(c.attemptIndex) || c.attemptIndex < 0 || c.attemptIndex >= attempts.length ||
        !positiveInteger(c.line) || !positiveInteger(c.column)) {
      gaps++
      continue
    }
    values.push({ expected: c.expected, actual: c.actual, passed: c.passed, attemptIndex: c.attemptIndex, line: c.line, column: c.column })
  }
  return { values, gaps }
}
export default class CaseEvidenceReporter {
  onInit(ctx) { this.root = ctx.config.root }
  async onTestRunEnd(modules, unhandledErrors = []) {
    const cases = []
    for (const mod of modules) {
      const classname = slash(relative(this.root, mod.moduleId))
      for (const test of mod.children.allTests()) {
        const result = test.result(), diagnostic = test.diagnostic()
        const attempts = test.attempts().map(a => ({ state: a.state, retryIndex: a.retryIndex, repeatIndex: a.repeatIndex, durationMs: number(a.duration), startTime: number(a.startTime), errors: errors(a.errors) }))
        const scopedLogs = test.logs().filter(l => l.taskId === test.id)
        const { values: syntheticComparisons, gaps: comparisonEvidenceGaps } = comparisons(test.meta(), attempts)
        cases.push({ classname, name: test.fullName, testId: test.id, file: `frontend/${classname}`, line: test.location?.line ?? null, column: test.location?.column ?? null, runnerStatus: result.state, status: result.state === 'passed' && (diagnostic?.flaky || attempts.some(a => a.state === 'failed')) ? 'flaky' : result.state, expectedFailure: test.options.fails === true, durationMs: number(diagnostic?.duration), startTime: number(diagnostic?.startTime), attempts, errors: errors(result.errors), logs: scopedLogs.map(l => ({ type: l.type, time: number(l.time), bytes: Buffer.byteLength(l.content) })), proofKind: 'vitest_runner_result', syntheticComparisons, comparisonEvidenceGaps, assertionEvidence: syntheticComparisons.length ? 'partial_explicit_synthetic_comparisons' : 'unavailable_for_successful_assertions' })
      }
    }
    cases.sort((a,b) => a.classname.localeCompare(b.classname) || a.name.localeCompare(b.name) || a.testId.localeCompare(b.testId))
    const output = resolve(this.root, 'test-results/vitest-case-evidence.json')
    await mkdir(dirname(output), { recursive: true })
    await writeFile(`${output}.tmp`, JSON.stringify({ schemaVersion: 1, runner: 'vitest', unhandledErrorCount: unhandledErrors.length, cases }) + '\n', { mode: 0o600 })
    await rename(`${output}.tmp`, output)
  }
}
