import { mkdir, writeFile, rename } from 'node:fs/promises'
import { dirname, relative, resolve } from 'node:path'
const slash = p => p.replaceAll('\\', '/')
const number = n => Number.isFinite(n) ? n : null
const value = input => typeof input === 'string' ? { bytes: Buffer.byteLength(input), redacted: true } : typeof input === 'number' && Number.isFinite(input) ? { redacted: true, type: 'number' } : typeof input === 'boolean' ? { value: input } : null
const errors = es => (es ?? []).map(e => ({ expected: value(e.expected), actual: value(e.actual), messageBytes: typeof e.message === 'string' ? Buffer.byteLength(e.message) : null }))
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
        cases.push({ classname, name: test.fullName, testId: test.id, file: `frontend/${classname}`, line: test.location?.line ?? null, column: test.location?.column ?? null, runnerStatus: result.state, status: result.state === 'passed' && (diagnostic?.flaky || attempts.some(a => a.state === 'failed')) ? 'flaky' : result.state, expectedFailure: test.options.fails === true, durationMs: number(diagnostic?.duration), startTime: number(diagnostic?.startTime), attempts, errors: errors(result.errors), logs: scopedLogs.map(l => ({ type: l.type, time: number(l.time), bytes: Buffer.byteLength(l.content) })), proofKind: 'vitest_runner_result', assertionEvidence: 'unavailable_for_successful_assertions' })
      }
    }
    cases.sort((a,b) => a.classname.localeCompare(b.classname) || a.name.localeCompare(b.name) || a.testId.localeCompare(b.testId))
    const output = resolve(this.root, 'test-results/vitest-case-evidence.json')
    await mkdir(dirname(output), { recursive: true })
    await writeFile(`${output}.tmp`, JSON.stringify({ schemaVersion: 1, runner: 'vitest', unhandledErrorCount: unhandledErrors.length, cases }) + '\n', { mode: 0o600 })
    await rename(`${output}.tmp`, output)
  }
}
