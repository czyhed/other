import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, readFile, rm, readdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('./bundle-host.mjs', import.meta.url));
async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), 'employee-host-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const src = join(root, 'dist'), out = join(root, 'release');
  await mkdir(src);
  await writeFile(join(root, 'package.json'), '{"type":"module"}');
  await writeFile(join(src, 'main.js'), "import {label} from './model-policy-menu.js'; console.log(label);\n");
  await writeFile(join(src, 'preload.cjs'), 'module.exports = 1;');
  await writeFile(join(src, 'employee-preload.cjs'), 'module.exports = 2;');
  await writeFile(join(src, 'mock-auth.js'), "throw Error('do not ship this file');");
  return { src, out, build: () => spawnSync(process.execPath, [script, src, out], {encoding:'utf8'}) };
}
test('copied employee host can load its policy menu with no source tree or test login server', async t => {
  const {src, out, build} = await fixture(t);
  await writeFile(join(src, 'model-policy-menu.js'), "export const label = '企业模型';");
  const r=build(); assert.equal(r.status, 0, r.stderr);
  await rm(src, {recursive:true});
  const run=spawnSync(process.execPath,[join(out,'main.js')],{encoding:'utf8'});
  assert.equal(run.status,0,run.stderr); assert.equal(run.stdout.trim(),'企业模型');
  assert.deepEqual((await readdir(out)).sort(), ['employee-preload.cjs','main.js','preload.cjs']);
  assert.equal((await readFile(join(out,'employee-preload.cjs'),'utf8')).includes('module.exports'),true);
});
