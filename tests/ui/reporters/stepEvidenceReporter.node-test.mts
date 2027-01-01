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

test('synthetic evidence requires exact safe attachment and matching native expect outcome', () => {
  const temp = mkdtempSync(join(tmpdir(), 'qa-semantic-step-'));
  try {
    const reporter = new StepEvidenceReporter({outputFile: join(temp, 'evidence.json')});
    reporter.onBegin();
    const location = {file: resolve('tests/ui/fake.spec.ts'), line: 8, column: 1};
    const native = {category:'expect',title:'Expect "toBe"',duration:1,annotations:[],location,steps:[],attachments:[]};
    const body = {schema_version:1,kind:'synthetic_equality',matcher:'toBe',actual:12,expected:12,outcome:'passed',source:{file:'tests/ui/fake.spec.ts',line:8,column:1}};
    const attach = (payload: object) => ({name:'qa-synthetic-equality-v1',contentType:'application/vnd.qa.synthetic-equality+json',body:Buffer.from(JSON.stringify(payload))});
    const step = (payload: object, nativeSteps: object[] = [native]) => ({category:'test.step',title:'synthetic-equality',duration:2,annotations:[],location,steps:nativeSteps,attachments:[attach(payload)]});
    const item = {id:'exact-case',parent:{project:()=>({name:'chromium'})},location};
    const result = {retry:0,status:'passed',duration:10,errors:[],stdout:[],stderr:[],steps:[
      step(body),
      step({...body, actual:'PRIVATE_SENTINEL',expected:'PRIVATE_SENTINEL'}),
      step({...body, actual:13}),
      step(body, []),
      step({...body, source:{...body.source,file:'../private.ts'}}),
      step({...body, extra:'PRIVATE_SENTINEL'}),
    ]};
    reporter.onTestEnd(item as unknown as Parameters<StepEvidenceReporter['onTestEnd']>[0],result as unknown as Parameters<StepEvidenceReporter['onTestEnd']>[1]);
    reporter.onEnd();
    const raw=readFileSync(join(temp,'evidence.json'),'utf8');
    const proof=JSON.parse(raw).cases[0].steps.filter((entry: {synthetic_equality: unknown})=>entry.synthetic_equality).map((entry: {synthetic_equality: unknown})=>entry.synthetic_equality);
    assert.equal(proof.length,1);
    assert.equal(proof[0].actual,12);
    assert.equal(proof[0].expected,12);
    assert(!raw.includes('PRIVATE_SENTINEL'));
    assert(!raw.includes('../private.ts'));
  } finally {
    rmSync(temp,{recursive:true,force:true});
  }
});
