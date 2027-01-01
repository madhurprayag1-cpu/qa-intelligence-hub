import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
import StepEvidenceReporter from './stepEvidenceReporter.ts';

test('records actual attempt and assertion metadata without raw values', () => {
  const temp = mkdtempSync(join(tmpdir(), 'qa-step-'));
  try {
    const outputFile = join(temp, 'evidence.json');
    const reporter = new StepEvidenceReporter({outputFile});
    reporter.onBegin();
    const location = {file: resolve('tests/ui/fake.spec.ts'), line: 8, column: 1};
    const item = {id:'exact-case',parent:{project:()=>({name:'chromium'})},location};
    const result = {retry:0,status:'passed',duration:10,errors:[],stdout:['PRIVATE_SENTINEL'],stderr:[],steps:[{category:'expect',title:'Expect "toHaveText PRIVATE_SENTINEL"',params:{expected:'PRIVATE_SENTINEL'},subtitle:'PRIVATE_SENTINEL',duration:1,annotations:[],location:{...location,line:9},steps:[]}]};
    reporter.onTestEnd(item as unknown as Parameters<StepEvidenceReporter['onTestEnd']>[0], result as unknown as Parameters<StepEvidenceReporter['onTestEnd']>[1]);
    reporter.onEnd();
    const raw=readFileSync(outputFile,'utf8');
    assert(!raw.includes('PRIVATE_SENTINEL'));
    const [record]=JSON.parse(raw).cases;
    assert.equal(record.test_id,'exact-case');
    assert.equal(record.project,'chromium');
    assert.equal(record.steps[0].source.line,9);
    assert.equal(record.steps[0].operation,'toHaveText');
    assert.equal(record.steps[0].outcome,'completed');
  } finally {
    rmSync(temp,{recursive:true,force:true});
  }
});
