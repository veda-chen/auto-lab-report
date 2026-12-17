/** Node-side regression checks for the DSH bundle (no Python subprocess needed). */
import assert from 'node:assert/strict';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const mod = await import(pathToFileURL(path.join(root, 'index.js')).href);

let tool;
let projection;
let skill;
const policy = { mode: 'workspace-write', workspaceRoot: process.cwd(), additionalWritableRoots: [] };
let confineCalls = 0;
const ctx = {
  skills: { register(value) { skill = value; return () => {}; } },
  tools: { register(value) { tool = value; return () => {}; } },
  workingDirectory: { ensure: async () => process.cwd(), host: () => undefined },
  sandboxPolicy: { resolve: () => policy },
  sandbox: { confine: async (argv) => { confineCalls += 1; return { argv, enforcement: 'full' }; } },
  get(name) {
    if (name === 'sessionProjections') {
      return { register: async (definition) => { projection = definition; return {}; } };
    }
    return undefined;
  },
};
await mod.apply(ctx, {});
assert.equal(skill.name, 'auto-lab-report');
assert.equal(tool.name, 'auto_lab_report');
assert.equal(projection.stateVersion, 2);
assert.equal(typeof tool.output.render, 'function');

let state = projection.init({}, 0);
const event = (seq, meta) => ({ type: 'tool/result', seq, data: { message: { isError: false }, meta } });
const gateMeta = (verdict) => ({
  autoLabReport: {
    action: 'validate', ok: verdict === 'PASS', exit_code: verdict === 'PASS' ? 0 : 2, summary: 'gate',
    gate: { verdict, counts: { PASS: 1, NEEDS_FIXES: 0, UNVERIFIED: 0 }, issues: [] },
  },
});

state = projection.apply(state, event(10, gateMeta('PASS')));
assert.equal(state.gate.stale, false);
state = projection.apply(state, event(11, { autoLabReport: { action: 'environment', ok: true, exit_code: 0, summary: 'ok' } }));
assert.equal(state.gate.stale, false, 'read-only auto_lab_report actions must not invalidate a gate');
state = projection.apply(state, event(12, { autoLabReport: { action: 'render_docx', ok: true, exit_code: 0, summary: 'rendered' } }));
assert.equal(state.gate.stale, true, 'render_docx must invalidate an older gate');
state = projection.apply(state, event(13, gateMeta('PASS')));
assert.equal(state.gate.stale, false);
state = projection.apply(state, event(14, { operation: 'update', path: 'report.md' }));
assert.equal(state.gate.stale, true, 'write/edit results must invalidate an older gate');
state = projection.apply(state, event(15, gateMeta('UNVERIFIED')));
state = projection.apply(state, event(16, { autoLabReport: { action: 'validate', ok: false, exit_code: 3, summary: 'bad' } }));
assert.equal(state.gate.invalid, true);
assert.equal(state.gate.verdict, '');
assert.throws(() => projection.stateSchema.parse({ lastAction: 1, lastSeq: 0, evidence: {}, gate: null }));
assert.equal(projection.apply(state, { type: 'assistant/message', seq: 99 }), state);

const exec = { agent: { session: {} }, signal: new AbortController().signal };
const rejects = async (args, pattern) => {
  await assert.rejects(() => tool.execute(args, exec), pattern);
};
policy.mode = 'read-only';
await rejects({ action: 'render_docx', template: 't.docx' }, /read-only/);
policy.mode = 'workspace-write';
await rejects({ action: 'validate', dir: path.dirname(path.dirname(process.cwd())) }, /越出|边界/);
await rejects({ action: 'validate', dir: '.', draft: path.join(path.dirname(path.dirname(process.cwd())), 'outside.md') }, /越出|边界/);
await rejects({ action: 'probe_template', dir: '.', args: ['--template', 't.docx', '--out', path.join(path.dirname(path.dirname(process.cwd())), 'x.md')] }, /越出|边界/);
assert.equal(confineCalls, 0, 'path/policy rejections must happen before spawning');

console.log('plugin selftest passed');
