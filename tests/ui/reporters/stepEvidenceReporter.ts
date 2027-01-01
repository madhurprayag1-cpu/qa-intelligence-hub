import type { Reporter, TestCase, TestResult, TestStep, Location } from '@playwright/test/reporter';
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, relative, resolve, sep } from 'node:path';

const categories = new Set(['expect', 'pw:api', 'test.step', 'fixture', 'hook', 'test.attach']);
const operations = new Set(['Navigate','Click','Fill','Press','Select option','Check','Uncheck','Wait for selector','Reload','Evaluate','Fetch','Get','Post','Put','Patch','Delete','Screenshot','Hover','Tap','Type','Scroll into view','Wait for response','Wait for request','toBe','toEqual','toStrictEqual','toBeTruthy','toBeFalsy','toBeDefined','toBeUndefined','toBeNull','toBeNaN','toBeGreaterThan','toBeGreaterThanOrEqual','toBeLessThan','toBeLessThanOrEqual','toBeCloseTo','toContain','toContainEqual','toHaveLength','toHaveProperty','toMatch','toMatchObject','toThrow','toBeVisible','toBeHidden','toBeAttached','toBeChecked','toBeDisabled','toBeEditable','toBeEnabled','toBeEmpty','toBeFocused','toBeInViewport','toContainText','toHaveText','toHaveValue','toHaveValues','toHaveAttribute','toHaveClass','toHaveCount','toHaveCSS','toHaveId','toHaveJSProperty','toHaveTitle','toHaveURL','toHaveScreenshot','toMatchSnapshot','toBeOK','toHaveAccessibleName','toHaveAccessibleDescription','toHaveAccessibleErrorMessage','toMatchAriaSnapshot']);
function source(location?: Location) {
  if (!location) return null;
  const file = relative(process.cwd(), location.file).split(sep).join('/');
  if (!/^tests\/ui\/[\w./-]+\.[cm]?tsx?$/.test(file) || file.split('/').includes('..')) return null;
  return {file, line: location.line, column: location.column};
}
function operation(step: TestStep) {
  if (step.category === 'expect') {
    const matcher = /^Expect "(?:poll )?(?:soft )?(?:not )?(to\w+)(?:\b|\s)/.exec(step.title)?.[1];
    return matcher && operations.has(matcher) ? matcher : 'custom-or-unidentified-expect';
  }
  return operations.has(step.title) ? step.title : categories.has(step.category) ? step.category : 'other';
}
function collect(steps: TestStep[], depth = 0): Record<string, unknown>[] {
  return steps.flatMap(step => {
    const category = categories.has(step.category) ? step.category : 'other';
    const skipped = (step.annotations ?? []).some(a => a.type === 'skip' || a.type === 'fixme');
    return [{category, operation: operation(step), source: source(step.location), duration_ms: step.duration,
      outcome: step.error ? 'error' : step.duration < 0 ? 'incomplete' : 'completed',
      error_kind: step.error ? category === 'expect' ? 'assertion' : category === 'pw:api' ? 'playwright' : 'step' : null,
      depth, skipped}, ...collect(step.steps, depth + 1)];
  });
}

export default class StepEvidenceReporter implements Reporter {
  private readonly output: string;
  private readonly cases: Record<string, unknown>[] = [];
  constructor(options: {outputFile?: string} = {}) {
    this.output = resolve(options.outputFile ?? 'test-results/playwright-step-evidence.json');
  }
  onBegin() { mkdirSync(dirname(this.output), {recursive: true}); rmSync(this.output, {force: true}); this.cases.length = 0; }
  onTestEnd(test: TestCase, result: TestResult) {
    this.cases.push({test_id: test.id, project: test.parent.project()?.name ?? '', source: source(test.location),
      retry: result.retry, status: result.status, duration_ms: result.duration, error_count: result.errors.length,
      stdout_entries: result.stdout.length, stderr_entries: result.stderr.length, steps: collect(result.steps)});
  }
  onEnd() {
    this.cases.sort((a, b) => String(a.test_id).localeCompare(String(b.test_id)) || Number(a.retry) - Number(b.retry));
    writeFileSync(this.output, JSON.stringify({schema_version: 1, evidence_level: 'playwright_step_events', cases: this.cases}) + '\n', 'utf8');
  }
}
