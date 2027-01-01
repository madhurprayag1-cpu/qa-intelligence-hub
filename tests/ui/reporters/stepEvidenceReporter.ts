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
type SyntheticEquality = {
  kind: 'synthetic_equality'; matcher: 'toBe'; actual: number | boolean; expected: number | boolean;
  outcome: 'passed' | 'failed'; source: {file: string; line: number; column: number};
};
function safeScalar(value: unknown): value is number | boolean {
  return typeof value === 'boolean' ||
    typeof value === 'number' && Number.isSafeInteger(value) && Math.abs(value) <= 1_000_000 && !Object.is(value, -0);
}
function syntheticEquality(step: TestStep): SyntheticEquality | null {
  if (step.category !== 'test.step' || step.title !== 'synthetic-equality') return null;
  // A wrapper emits one native expect and one named attachment, both nested in
  // the same real step. Mere body shape/claimed status is not sufficient.
  const native = step.steps.filter(child => child.category === 'expect' && operation(child) === 'toBe');
  if (native.length !== 1 || native[0].duration < 0 || step.duration < 0) return null;
  const attached = [...(step.attachments ?? []), ...step.steps.flatMap(child => child.attachments ?? [])];
  const candidates = attached.filter(attachment => attachment.name === 'qa-synthetic-equality-v1' &&
    attachment.contentType === 'application/vnd.qa.synthetic-equality+json');
  // Playwright may expose the same attachment in both parent and child.
  const unique = [...new Set(candidates.map(attachment => attachment.body?.toString('utf8')))];
  if (unique.length !== 1 || typeof unique[0] !== 'string' || Buffer.byteLength(unique[0]) > 512) return null;
  try {
    const item = JSON.parse(unique[0]);
    if (!item || typeof item !== 'object' ||
        Object.keys(item).sort().join(',') !== 'actual,expected,kind,matcher,outcome,schema_version,source' ||
        item.schema_version !== 1 || item.kind !== 'synthetic_equality' || item.matcher !== 'toBe' ||
        !safeScalar(item.actual) || !safeScalar(item.expected) || typeof item.actual !== typeof item.expected) return null;
    const loc = item.source;
    if (!loc || typeof loc.file !== 'string' || !/^tests\/ui\/[\w./-]+\.[cm]?tsx?$/.test(loc.file) ||
        loc.file.split('/').includes('..') || !Number.isInteger(loc.line) || loc.line < 1 ||
        !Number.isInteger(loc.column) || loc.column < 1) return null;
    const observed = native[0].error ? 'failed' : 'passed';
    if (item.outcome !== observed || observed !== (Object.is(item.actual, item.expected) ? 'passed' : 'failed') ||
        Boolean(step.error) !== (observed === 'failed')) return null;
    return {kind: 'synthetic_equality', matcher: 'toBe', actual: item.actual, expected: item.expected,
      outcome: observed, source: {file: loc.file, line: loc.line, column: loc.column}};
  } catch {
    return null;
  }
}
function collect(steps: TestStep[], depth = 0): Record<string, unknown>[] {
  return steps.flatMap(step => {
    const category = categories.has(step.category) ? step.category : 'other';
    const skipped = (step.annotations ?? []).some(a => a.type === 'skip' || a.type === 'fixme');
    const comparison = syntheticEquality(step);
    // An ordinary step never requested operand capture. A recognized wrapper
    // did, so an unavailable or malformed result is an explicit proof gap.
    const comparisonGap = step.category === 'test.step' && step.title === 'synthetic-equality' && comparison === null;
    return [{category, operation: operation(step), source: source(step.location), duration_ms: step.duration,
      outcome: step.error ? 'error' : step.duration < 0 ? 'incomplete' : 'completed',
      error_kind: step.error ? category === 'expect' ? 'assertion' : category === 'pw:api' ? 'playwright' : 'step' : null,
      depth, skipped, synthetic_equality: comparison, ...(comparisonGap ? {synthetic_equality_gap: true} : {})}, ...collect(step.steps, depth + 1)];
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
