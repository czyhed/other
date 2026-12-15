// Opt-in real HTTPS acceptance: no API interception, only disposable loopback resources.
// electron tests/mvp.cjs --origin https://127.0.0.1:19443 --credentials <0600 file>
//   --ca <local certificate> --evidence <directory>
const assert = require('node:assert/strict');
// The isolated account scenario exercises these helpers without starting live acceptance.
const adminApp = `!!document.querySelector('.admin-app')`;
module.exports = {readAccount, disableDisposable, adminApp, accountRow};
// Electron owns require.main even for a direct CLI launch. Only require() supplies a CJS parent here.
if (module.parent) return;
const { app, BrowserWindow, session } = require('electron');
const { X509Certificate, randomBytes } = require('node:crypto');
const { readFileSync, statSync, mkdtempSync, mkdirSync, writeFileSync, rmSync } = require('node:fs');
const { join, resolve } = require('node:path');
const { tmpdir } = require('node:os');
const { parseArgs } = require('node:util');
const { values } = parseArgs({ args: process.argv.slice(2), options: {
  origin: {type:'string'}, credentials: {type:'string'}, ca: {type:'string'}, evidence: {type:'string'},
}});
const origin = new URL(values.origin);
if (origin.protocol !== 'https:') {
  // Uncaught startup assertions can leave Electron waiting on a native error dialog.
  console.error('Acceptance requires an https: origin');
  app.exit(1);
  return;
}
assert.equal(origin.hostname, '127.0.0.1');
assert.ok(Number(origin.port) >= 1024);
assert.equal(origin.href, origin.origin + '/');
assert.equal(statSync(values.credentials).mode & 0o077, 0, 'Use a private local credential file');
const [username, password] = readFileSync(values.credentials, 'utf8').trimEnd().split('\n');
assert.ok(username && password);
const fingerprint = new X509Certificate(readFileSync(values.ca)).fingerprint256;
const evidence = resolve(values.evidence);
mkdirSync(evidence, {recursive:true, mode:0o700});
const profile = mkdtempSync(join(tmpdir(), 'admin-mvp-live-'));
app.setPath('userData', profile);
app.commandLine.appendSwitch('disable-background-networking');
const requests = [], errors = [], windows = [], results = [];
let accountCreated = false;
let cleanup = async () => {};
const record = label => { results.push(label); console.log('PASS: ' + label); };
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function browser(name) {
  const isolated = session.fromPartition(`mvp-${name}-${randomBytes(6).toString('hex')}`);
  isolated.setCertificateVerifyProc(({hostname, certificate}, callback) => {
    try {
      callback(hostname === origin.hostname && new X509Certificate(certificate.data).fingerprint256 === fingerprint ? 0 : -3);
    } catch { callback(-3); }
  });
  isolated.webRequest.onBeforeRequest((details, callback) => {
    const url = new URL(details.url);
    const same = url.origin === origin.origin;
    requests.push({method:details.method, path:url.pathname, period:url.searchParams.get('period'), sameOrigin:same});
    callback({cancel:!same});
  });
  isolated.webRequest.onCompleted(details => {
    if (name === 'superadmin' && details.method === 'POST' && details.statusCode === 201 &&
        new URL(details.url).pathname === '/api/admin/accounts') accountCreated = true;
    if (details.statusCode >= 500) errors.push(`HTTP ${details.statusCode}: ${new URL(details.url).pathname}`);
  });
  const win = new BrowserWindow({show:false, width:1930, height:815, useContentSize:true,
    webPreferences:{session:isolated, sandbox:true, backgroundThrottling:false}});
  win.webContents.on('render-process-gone', () => errors.push('renderer exited'));
  windows.push(win);
  return win;
}
function js(win, source) { return win.webContents.executeJavaScript(source); }
async function wait(win, source, label) {
  for (let n=0; n<150; n++) { if (await js(win, source)) return; await pause(40); }
  throw Error(label);
}
async function click(win, label, scope='main') {
  const selector = `[...document.querySelectorAll(${JSON.stringify(scope + ' :is(button, a[href])')})].find(b => !b.disabled && b.textContent.trim() === ${JSON.stringify(label)})`;
  await wait(win, selector + ' !== undefined', 'Missing action: ' + label);
  await js(win, selector + '.click()');
}
async function fillField(win, selector, value) {
  await wait(win, `!!document.querySelector(${JSON.stringify(selector)})`, 'Form field missing');
  await js(win, `document.querySelector(${JSON.stringify(selector)}).focus(); document.querySelector(${JSON.stringify(selector)}).select();`);
  await win.webContents.insertText(value);
}
function accountRow(username) {
  return `[...document.querySelectorAll('tbody tr')].find(row => row.querySelector('th')?.textContent === ${JSON.stringify(username)})`;
}
async function accountAction(win, username, label) {
  const target = accountRow(username);
  const action = `${target} && [...${target}.querySelectorAll('button')].find(b=>!b.disabled && b.textContent.trim()===${JSON.stringify(label)})`;
  await wait(win, `!!(${action})`, 'Account action missing: ' + label);
  await js(win, `(${action}).click()`);
}
async function readAccount(win, {username, id}) {
  const size = 50;
  for (let page = 1; page <= 10_000; page++) {
    const listed = await request(win, `accounts?page=${page}&page_size=${size}`);
    assert.equal(listed.status, 200);
    const row = listed.data.items.find(item => item.username === username);
    if (row) {
      if (id) assert.equal(row.id, id, 'Disposable account identity changed');
      return row;
    }
    if (page * size >= listed.data.total) break;
  }
  assert.fail('Account not returned after mutation');
}
async function disableDisposable(win, target, csrf) {
  const account = await readAccount(win, target);
  if (!account.enabled) return;
  const stopped = await request(win, 'accounts/' + account.id, 'PATCH', {enabled:false, expected_generation:account.generation}, csrf);
  assert.equal(stopped.status, 200, 'Could not disable the disposable browser account');
  assert.equal(stopped.data.enabled, false);
}
async function dialogClosed(win) {
  await wait(win, `!document.querySelector('dialog[open]')`, 'Account dialog did not close after readback');
}
async function screenshot(win, label) {
  await js(win, 'new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
  writeFileSync(join(evidence, `${label}.png`), (await win.webContents.capturePage()).toPNG());
}
async function checkBrand(win) {
  await wait(win, `document.querySelector('.admin-brand img')?.naturalWidth > 0`, 'AJAZZ logo must load');
  assert.equal(await js(win, `document.querySelector('.admin-brand').textContent`), 'AJAZZAI 管理后台');
  assert.equal(await js(win, `document.querySelector('.admin-brand').checkVisibility()`), true, 'AJAZZ brand must stay visible');
}
async function login(win, account, secret) {
  await win.loadURL(origin.origin + '/');
  await wait(win, `!!document.querySelector('input[name="username"]')`, 'Login form missing');
  await js(win, `document.querySelector('input[name="username"]').value=${JSON.stringify(account)};
    document.querySelector('input[type="password"]').value=${JSON.stringify(secret)};
    document.querySelector('form').requestSubmit();`);
  await wait(win, adminApp, 'Login did not reach the application');
}
async function request(win, path, method='GET', body, csrf) {
  return js(win, `(async()=>{const response=await fetch(${JSON.stringify('/api/admin/' + path)}, {
    method:${JSON.stringify(method)}, headers:{'Content-Type':'application/json',
      ${csrf ? `'X-CSRF-Token':${JSON.stringify(csrf)},` : ''}},
    ${body === undefined ? '' : `body:JSON.stringify(${JSON.stringify(body)}),`}
    credentials:'same-origin'});let data=null;try{data=await response.json()}catch{};
    return {status:response.status,data};})()`);
}
async function main() {
  const superadmin = browser('superadmin');
  await superadmin.loadURL(origin.origin + '/');
  await wait(superadmin, `!!document.querySelector('input[name="username"]')`, 'Login form missing');
  await screenshot(superadmin, 'login-desktop');
  const beforeScan = requests.length;
  await js(superadmin, `document.querySelector('#login-tab-qr').click()`);
  await wait(superadmin, `document.body.innerText.includes('钉钉扫码未配置，请使用管理员账号登录。')`, 'Unconfigured QR state missing');
  const starts = requests.slice(beforeScan).filter(row => row.path === '/api/admin/auth/dingtalk/start');
  assert.equal(starts.length, 1, 'The QR tab must start exactly one attempt');
  assert.equal(starts[0].method, 'POST');
  assert.equal((await request(superadmin, 'auth/me')).status, 401);
  assert.equal(await js(superadmin, adminApp), false);
  await screenshot(superadmin, 'qr-unconfigured');
  record('unconfigured administrator QR starts once, shows the safe unavailable state and remains logged out');
  await login(superadmin, username, password);
  const me = await request(superadmin, 'auth/me');
  assert.equal(me.status, 200); assert.equal(me.data.role, 'superadmin');
  record('real HTTPS account login returns the server-authoritative superadmin role');
  await wait(superadmin, `!!document.querySelector('[aria-label="模型调用分析"]')`, 'Live Magpie analysis missing');
  assert.equal(await js(superadmin, `document.querySelector('[aria-label="时间范围"] [aria-pressed="true"]').textContent`), '今天');
  assert.equal(await js(superadmin, `document.querySelector('.admin-sidebar').innerText.includes('运行概况')`), false);
  assert.ok(await js(superadmin, `(() => {
    const links = [...document.querySelectorAll('.admin-nav a')];
    const first = links[0].getBoundingClientRect();
    return links.every(link => {const box = link.getBoundingClientRect(); return !!link.querySelector('svg')
      && Math.abs(box.left-first.left)<1 && Math.abs(box.right-first.right)<1;});
  })()`));
  await screenshot(superadmin, 'design-today-sidebar');
  const panelHeight = await js(superadmin, `document.querySelector('[aria-label="全平台消耗趋势"]').getBoundingClientRect().height`);
  await click(superadmin, '数据表', '[aria-label="全平台消耗趋势"]');
  await wait(superadmin, `!!document.querySelector('dialog:modal')`, 'Data table must be a floating modal');
  assert.equal(await js(superadmin, `document.querySelector('[aria-label="全平台消耗趋势"]').getBoundingClientRect().height`), panelHeight);
  await screenshot(superadmin, 'design-data-modal-desktop');
  const designCdp = superadmin.webContents.debugger;
  designCdp.attach('1.3');
  await designCdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  assert.ok(await js(superadmin, `(() => {const r=document.querySelector('dialog:modal').getBoundingClientRect();
    return r.left>=16 && r.right<=document.documentElement.clientWidth-16 && r.bottom<=innerHeight;})()`));
  await screenshot(superadmin, 'design-data-modal-mobile');
  await click(superadmin, '关闭', 'dialog[open]');
  await designCdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  designCdp.detach();
  assert.equal(await js(superadmin, `!!document.querySelector('dialog:modal')`), false);
  await click(superadmin, '近 7 天', '[aria-label="时间范围"]');
  await wait(superadmin, `location.hash.includes('period=7d') && !!document.querySelector('[aria-label="模型调用分析"]')`, 'Seven-day overview missing');
  record('design feedback: today default, aligned icon menus, and floating data tables at desktop and 390px');
  for (const [label, form] of [['柱状图','bar'],['面积图','area'],['折线图','line']]) {
    await click(superadmin, label, '[aria-label="全平台消耗趋势"]');
    await wait(superadmin, `!!document.querySelector('[aria-label="全平台消耗趋势"] .bucket-plot-${form}')`, 'Consumption chart did not change');
  }
  await click(superadmin, '调用次数分布');
  await wait(superadmin, `!!document.querySelector('.overview-model-bars li')`, 'Live public-model distribution missing');
  await click(superadmin, '调用次数排行');
  const gateway = await request(superadmin, 'overview?period=7d');
  assert.equal(gateway.status, 200);
  const shownModels = await js(superadmin, `[...document.querySelectorAll('.overview-model-rank tbody th')].map(node=>node.textContent)`);
  assert.deepEqual([...shownModels].sort(), gateway.data.models.map(row=>row.id).sort());
  await screenshot(superadmin, 'overview-desktop');
  for (const [label, period] of [['今天','today'],['近 30 天','30d'],['近 7 天','7d']]) {
    const before = requests.length;
    await click(superadmin, label, '[aria-label="时间范围"]');
    await wait(superadmin, `location.hash.includes('period=${period}') && !!document.querySelector('[aria-label="模型调用分析"]')`, 'Preset not rendered');
    assert.ok(requests.slice(before).some(row => row.path === '/api/admin/overview' && row.period === period));
  }
  const beforeCustom = requests.length;
  await click(superadmin, '自选日期', '[aria-label="时间范围"]');
  const today = new Date().toISOString().slice(0,10);
  await js(superadmin, `document.querySelector('[name="dateFrom"]').value=${JSON.stringify(today)};
    document.querySelector('[name="dateThrough"]').value=${JSON.stringify(today)};
    document.querySelector('.workspace-dates').requestSubmit();`);
  await wait(superadmin, `location.hash.includes('period=custom') && document.querySelector('main')?.innerText.includes('AJAZZ 已采集派发')`, 'Custom ledger view missing');
  assert.ok(!requests.slice(beforeCustom).some(row=>row.path === '/api/admin/overview'));
  assert.equal(await js(superadmin, `!!document.querySelector('[aria-label="模型调用分析"]')`), false);
  record('real Magpie chart forms, public model rows and three presets work; custom dates use only the ledger');
  await click(superadmin, '权限管理', '.admin-nav');
  await wait(superadmin, `!!document.querySelector('.roster-table tbody td')`, 'Live employee roster missing');
  const rosterWeight = await js(superadmin, `getComputedStyle(document.querySelector('.roster-table tbody td')).fontWeight`);
  await fillField(superadmin, '[name="employeeSearch"]', 'acceptance-no-match-' + randomBytes(8).toString('hex'));
  await click(superadmin, '搜索', '[aria-label="搜索员工名册"]');
  await wait(superadmin, `document.querySelector('main')?.innerText.includes('没有匹配的员工')`, 'Live roster search missing');
  await click(superadmin, '重置', '[aria-label="搜索员工名册"]');
  await wait(superadmin, `!!document.querySelector('.roster-table tbody td')`, 'Live roster search reset did not restore employees');
  await click(superadmin, '模型管理', '.admin-nav');
  await wait(superadmin, `!!document.querySelector('[aria-label="员工模型分配表"] tbody th')`, 'Live model assignment table missing');
  assert.equal(await js(superadmin, `getComputedStyle(document.querySelector('[aria-label="员工模型分配表"] tbody th')).fontWeight`), rosterWeight);
  await click(superadmin, '分配', '[aria-label="员工模型分配表"]');
  await wait(superadmin, `!!document.querySelector('dialog[open] .v3-dialog-head')`, 'Live model assignment dialog missing');
  await click(superadmin, '关闭', 'dialog[open]');
  record('live roster search and reset work, and model assignment uses the roster body weight');
  await click(superadmin, '用量详情', '.admin-nav');
  await wait(superadmin, `!!document.querySelector('.workspace-filters [name="modelId"] option:not([value=""])') && !document.querySelector('.report-results[aria-busy="true"]')`, 'Live usage filters missing');
  await click(superadmin, '近 7 天', '.workspace-filters');
  await wait(superadmin, `location.hash.includes('period=7d') && !document.querySelector('.report-results[aria-busy="true"]')`, 'Live usage date did not settle');
  const selectedUsage = await js(superadmin, 'location.hash');
  await click(superadmin, '近 7 天', '.workspace-filters');
  await click(superadmin, '用量详情', '.admin-nav');
  await js(superadmin, `new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
  assert.equal(await js(superadmin, 'location.hash'), selectedUsage);
  assert.equal(await js(superadmin, `!!document.querySelector('.report-results[aria-busy="true"], .admin-subnav [href^="#/settings"]')`), false);
  record('live usage preserves the selected date when clicked repeatedly and settings has one sidebar entry');
  const credential = {username:'acceptance-' + randomBytes(8).toString('hex'), password:randomBytes(24).toString('base64url')};
  await js(superadmin, `location.hash='/settings/accounts'`);
  await click(superadmin, '新建管理员');
  await fillField(superadmin, 'dialog [name="username"]', credential.username);
  await fillField(superadmin, 'dialog [name="password"]', credential.password);
  // Arm cleanup before the first readback, but never disable a pre-existing account on conflict.
  let account = {username:credential.username};
  cleanup = async () => {
    if (!accountCreated) return;
    await disableDisposable(superadmin, account, me.data.csrf_token);
    accountCreated = false;
  };
  await click(superadmin, '确认创建', 'dialog');
  await dialogClosed(superadmin);
  assert.ok(accountCreated, 'The settings form must create a new account');
  account = await readAccount(superadmin, account);
  assert.equal(account.role, 'admin');
  assert.ok(await js(superadmin, `!!(${accountRow(account.username)})`), 'Creation shows the account on its sorted page');
  record('superadmin creates an ordinary account through the real settings form and reads it back');
  const ordinary = browser('ordinary');
  await login(ordinary, credential.username, credential.password);
  const normalMe = await request(ordinary, 'auth/me');
  assert.equal(normalMe.status, 200); assert.equal(normalMe.data.role, 'admin');
  assert.equal((await request(ordinary, 'accounts')).status, 403);
  assert.equal((await request(ordinary, 'accounts', 'POST', credential, normalMe.data.csrf_token)).status, 403);
  record('ordinary password login works, and server-side account read/write access is denied');
  for (const [path, heading] of [['/employees','权限管理'],['/models','模型管理'],['/gateway','网关治理'],['/skills','Skill 管理'],['/overview/usage','用量详情'],['/overview/calls','调用日志']]) {
    await js(ordinary, `location.hash=${JSON.stringify(path)}`);
    await wait(ordinary, `document.querySelector('main')?.innerText.includes(${JSON.stringify(heading)})`, 'Business menu missing: ' + heading);
    assert.equal(await js(ordinary, `parseFloat(getComputedStyle(document.querySelector('.admin-main')).paddingRight)`), 24,
      'Desktop content keeps the same right gutter on every business page');
    await checkBrand(ordinary);
    if (path === '/models') await screenshot(ordinary, 'brand-models-desktop');
    if (path === '/overview/usage') {
      await wait(ordinary, `document.querySelector('[aria-label="图表统计维度"] [aria-pressed="true"]')?.textContent === '按部门'`, 'Usage defaults to department');
      await wait(ordinary, `!!document.querySelector('[aria-label="部门消耗排行"] table')`, 'Usage tables loaded');
      assert.equal(await js(ordinary, `!!document.querySelector('.usage-coverage')`), false);
      await screenshot(ordinary, 'design-usage-department');
      await click(ordinary, '按模型');
      await wait(ordinary, `!!document.querySelector('[aria-label="模型调用分析图例"] [aria-pressed]')`, 'Live model charts loaded');
      for (const [title, name] of [['消耗分布', 'spend'], ['模型调用分析', 'requests']]) {
        const chart = `section[aria-label="${title}"]`;
        assert.ok(await js(ordinary, `(() => {
          const panel = document.querySelector(${JSON.stringify(chart)});
          const legend = panel.querySelector('.usage-chart-legend').getBoundingClientRect();
          const button = panel.querySelector('.usage-chart-data').getBoundingClientRect();
          return button.top >= legend.bottom && Math.abs(button.x + button.width / 2 - legend.x - legend.width / 2) < 1;
        })()`), `${title} data table is below its centered legend`);
        await js(ordinary, `document.querySelector(${JSON.stringify(chart)}).scrollIntoView({block:'center'})`);
        await screenshot(ordinary, `usage-${name}-table-trigger`);
        await click(ordinary, '数据表', chart);
        assert.ok(await js(ordinary, `(() => {
          const modal = document.querySelector('dialog:modal');
          const body = modal.querySelector('[role=region]');
          const close = modal.querySelector('header button');
          const top = close.getBoundingClientRect().top;
          body.scrollTop = body.scrollHeight;
          const box = close.getBoundingClientRect();
          return body.scrollTop > 60 && Math.abs(top - box.top) < 1 && close.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
        })()`), `${title} keeps Close clickable after scrolling`);
        await screenshot(ordinary, `usage-${name}-table-scrolled`);
        await click(ordinary, '关闭', 'dialog:modal');
        await dialogClosed(ordinary);
      }
      record('both live usage charts center the data-table trigger below the legend and keep Close fixed while scrolling');
    }
    if (path === '/overview/calls') {
      await wait(ordinary, `!!document.querySelector('[aria-label="AI 调用日志表格"]')`, 'Calls table loaded');
      assert.equal(await js(ordinary, `!!document.querySelector('.usage-coverage')`), false);
    }
  }
  await js(ordinary, `location.hash='/settings/accounts'`);
  await wait(ordinary, `document.querySelector('main')?.innerText.includes('无权限')`, 'Settings must deny ordinary administrators');
  await screenshot(ordinary, 'ordinary-settings-denied');
  record('all business routes render and direct settings navigation is denied');
  await accountAction(superadmin, credential.username, '停用');
  await click(superadmin, '确认停用', 'dialog');
  await dialogClosed(superadmin);
  account = await readAccount(superadmin, account);
  assert.equal(account.enabled, false);
  assert.equal((await request(ordinary, 'auth/me')).status, 401);
  await accountAction(superadmin, credential.username, '启用');
  await click(superadmin, '确认启用', 'dialog');
  await dialogClosed(superadmin);
  account = await readAccount(superadmin, account);
  assert.equal(account.enabled, true);
  assert.equal((await request(ordinary, 'auth/me')).status, 401);
  record('disable and re-enable leave the other browser session permanently revoked');
  await login(ordinary, credential.username, credential.password);
  await accountAction(superadmin, credential.username, '重置密码');
  await fillField(superadmin, 'dialog [name="password"]', randomBytes(24).toString('base64url'));
  await click(superadmin, '确认重置密码', 'dialog');
  await dialogClosed(superadmin);
  account = await readAccount(superadmin, account);
  assert.equal((await request(ordinary, 'auth/me')).status, 401);
  record('credential reset through the page revokes the newly issued ordinary session');
  await accountAction(superadmin, credential.username, '绑定钉钉');
  await fillField(superadmin, 'dialog [name="stable_user_id"]', 'synthetic-browser-' + randomBytes(8).toString('hex'));
  await js(superadmin, `document.querySelector('dialog input[type="checkbox"]').click()`);
  await click(superadmin, '确认绑定钉钉', 'dialog');
  await dialogClosed(superadmin);
  account = await readAccount(superadmin, account);
  assert.equal(account.dingtalk_bound, true);
  await accountAction(superadmin, credential.username, '解除绑定');
  await click(superadmin, '确认解除绑定', 'dialog');
  await dialogClosed(superadmin);
  account = await readAccount(superadmin, account);
  assert.equal(account.dingtalk_bound, false);
  record('page binding and withdrawal round-trip a synthetic identity without invoking a QR provider');
  await js(superadmin, `location.hash='/settings/accounts'`);
  await wait(superadmin, `!!(${accountRow(account.username)})`, 'Created account missing from the settings page');
  await checkBrand(superadmin);
  await screenshot(superadmin, 'accounts-desktop');
  const cdp=superadmin.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  assert.ok(await js(superadmin, 'document.documentElement.scrollWidth <= document.documentElement.clientWidth'), 'Settings overflow at 390px');
  await checkBrand(superadmin);
  await screenshot(superadmin, 'accounts-mobile');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride'); cdp.detach();
  record('settings reads real account data and fits a 390px viewport');
  await cleanup();
  assert.equal((await request(superadmin, 'auth/logout', 'POST', undefined, me.data.csrf_token)).status, 204);
  assert.equal((await request(superadmin, 'auth/me')).status, 401);
  assert.ok(requests.every(row => row.sameOrigin), 'Browser attempted an external request');
  assert.deepEqual(errors, ['HTTP 503: /api/admin/auth/dingtalk/start'], 'Only the single verified unconfigured QR response is expected');
  record('logout invalidates the cookie and all browser traffic stays on the local origin');
}
app.on('window-all-closed', () => {});
app.whenReady().then(main).then(() => finish(0), error => {
  console.error(error.message); results.push('FAIL: ' + error.message); finish(1);
});
async function finish(code) {
  try { await cleanup(); } catch { results.push('FAIL: disposable account cleanup'); code = 1; }
  writeFileSync(join(evidence, 'browser-results.json'), JSON.stringify({results,requests,errors}, null, 2));
  for (const win of windows) if (!win.isDestroyed()) win.destroy();
  app.exit(code);
}
process.on('exit', () => rmSync(profile, {recursive:true, force:true}));
