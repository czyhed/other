// Run on a desktop host after installing the apps/desktop development dependencies:
// node enterprise-workbench/checks/login-window.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {setTimeout: delay} = require('node:timers/promises');
const desktop = path.resolve(__dirname, '../../apps/desktop');
const electron = require(require.resolve('electron', {paths: [desktop]}));
const {chromium} = require(require.resolve('@playwright/test', {paths: [desktop]}));

async function exercise(dir, click) {
  const child = spawn(electron, [dir, '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1'], {
    env: {...process.env, LOCALAPPDATA: dir}, stdio: ['ignore', 'ignore', 'pipe'],
  });
  const exited = once(child, 'exit');
  let stderr = '';
  child.stderr.on('data', buf => { stderr += buf; });
  try {
    let url;
    for (let i = 0; i < 200 && !url; i++) {
      if (child.exitCode !== null) throw Error(`Login gate exited before interaction (${child.exitCode})`);
      url = stderr.match(/DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/[^\s]+)/)?.[1];
      if (!url) await delay(100);
    }
    assert.ok(url, 'Login gate did not become ready');
    const browser = await chromium.connectOverCDP(url);
    const ctx = browser.contexts()[0];
    const page = ctx.pages()[0] || await ctx.waitForEvent('page', {timeout: 10_000});
    const button = page.getByRole('button', {name: '使用钉钉登录'});
    await button.waitFor({timeout: 10_000});
    await page.waitForFunction(() => !document.querySelector('#login').disabled);
    assert.ok(await page.locator('img').evaluateAll(items => items.length === 2 && items.every(i => i.complete && i.naturalWidth > 0)));
    if (click) await button.click().catch(() => {}); // app.exit closes the renderer during the click.
    else await page.close();
    const timer = setTimeout(() => child.kill(), 5000);
    try { assert.equal((await exited)[0], click ? 42 : 0); } finally { clearTimeout(timer); }
  } finally {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
  }
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'employee-login-check-'));
  try {
    fs.writeFileSync(path.join(dir,'package.json'), JSON.stringify({name: 'employee-login-check', main:'gate.cjs'}));
    const gate = require.resolve('../desktop/login/window.cjs');
    fs.writeFileSync(path.join(dir,'gate.cjs'), `require(${JSON.stringify(gate)}).showLoginWindow(require('electron'));`);
    await exercise(dir, false);
    await exercise(dir, true);
    console.log('PASS: offline login page stays open without stdin, closes without authorizing, and accepts a login click');
  } finally { fs.rmSync(dir, {recursive:true, force:true}); }
})().catch(e => { console.error(e); process.exitCode=1; });
