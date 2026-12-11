const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { startGateway } = require('../owned-gateway.cjs');

const { spawnSync } = require('node:child_process');
const python = [process.env.PYTHON, 'python3', 'python', 'python3.11', 'python3.12', 'python3.13']
  .filter(Boolean).find(exe => spawnSync(exe, ['-P', '-V']).status === 0);

test('the supervisor receives its grant on the owner pipe, never through the process environment', async t => {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'gateway-pipe-'));
  t.after(() => fs.rmSync(cwd, {recursive: true, force: true}));
  const script = path.join(cwd, 'supervisor.py');
  fs.writeFileSync(script, `import sys, os\nassert 'WORKBENCH_INFERENCE_KEY' not in os.environ\nassert sys.stdin.buffer.readline(46) == b'K'*43+b'\\n'\nprint('ready', flush=True)\nassert sys.stdin.buffer.read() == b''`);
  const stop = await startGateway(python, script, {...process.env, WORKBENCH_INFERENCE_KEY:'K'.repeat(43)}, cwd);
  await stop();
});

test('the desktop distinguishes a cold-start timeout, an early exit and an invalid ready signal', async t => {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'gateway-status-'));
  t.after(() => fs.rmSync(cwd, {recursive: true, force: true}));
  const script = path.join(cwd, 'supervisor.py');
  for (const [source, code] of [
    ['raise SystemExit(73)', 'AJAZZ_GATEWAY_OCCUPIED'],
    ['raise SystemExit(124)', 'AJAZZ_GATEWAY_TIMEOUT'],
    ['raise SystemExit(1)', 'AJAZZ_GATEWAY_EXIT'],
    ["print('not ready', flush=True); input()", 'AJAZZ_GATEWAY_PROTOCOL'],
  ]) {
    fs.writeFileSync(script, source);
    await assert.rejects(startGateway(python, script, process.env, cwd), {code});
  }
});
