const assert = require('node:assert/strict');
const { json, delay } = require('./run.cjs');

module.exports = async ({ win, js, text, wait, click, fill, origin, serve, requests }) => {
  let role = 'superadmin', signedIn = true;
  let unauthorizedRoster = false, heldDepartment, holdDepartment = false, heldWrite;
  let employeeName = '先前会话的员工', allowFeatureReads = false;
  const csrf = 'shell-' + 'csrf';
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (path === '/api/admin/auth/me') return signedIn ? json(200, {csrf_token:csrf, role}) : json(401, {});
    if (path === '/api/admin/auth/login') {
      signedIn = true;
      return json(200, {csrf_token:'unused-login-token', role:'superadmin'});
    }
    if (path === '/api/admin/departments') {
      if (holdDepartment) return new Promise(resolve => { heldDepartment = resolve; });
      return json(200, {items:[{id:'d1', name:'测试部门'}, {id:'d2', name:'另一测试部门'}]});
    }
    if (path === '/api/admin/employees') {
      if (unauthorizedRoster) {
        for (let i = 0; !heldDepartment && i < 100; i++) await delay(10);
        return json(401, {});
      }
      return json(200, {items:[{id:'e1', name:employeeName, department_id:'d1', department:'测试部门', status:'active'}], total:1});
    }
    if (path === '/api/admin/employees/e1' && req.method === 'PATCH') {
      assert.equal(req.headers.get('X-CSRF-Token'), csrf, 'Writes use the token from /me');
      return new Promise(resolve => { heldWrite = resolve; });
    }
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/gateway/channels', '/api/admin/usage',
      '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    // The shell checks route identity, not data loading inside the independently replaced entries.
    if (allowFeatureReads && req.method === 'GET' && path.startsWith('/api/admin/')) return json(503, {});
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  const load = (hash = '') => win.loadURL(origin + '/' + hash);
  const menu = () => js(`[...document.querySelectorAll('nav[aria-label="管理后台导航"] :is(a, button)')].map(link => link.textContent.trim())`);
  const businessMenus = ['平台概览', '用量详情', '调用日志', '权限管理', '模型管理', '网关治理', 'Skill 管理'];
  await load();
  await text('平台概览');
  assert.deepEqual(await menu(), [...businessMenus, '系统管理']);
  assert.deepEqual(await js(`[...document.querySelectorAll('nav[aria-label="管理后台导航"] a')].map(link => link.getAttribute('href'))`),
    ['#/overview', '#/overview/usage', '#/overview/calls', '#/employees', '#/models', '#/gateway', '#/skills', '#/settings/accounts']);
  console.log('PASS: the three reporting pages have independent links and only a verified superadmin sees settings.');

  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Network.enable');
  const network = new Map();
  const canceled = new Set();
  cdp.on('message', (_event, method, data) => {
    if (method === 'Network.requestWillBeSent') network.set(data.requestId, `${data.request.method} ${new URL(data.request.url).pathname}`);
    if (method === 'Network.loadingFailed' && data.canceled) canceled.add(network.get(data.requestId));
  });
  const until = async (predicate, description) => {
    for (let i = 0; i < 100; i++) { if (predicate()) return; await delay(20); }
    assert.fail(description);
  };

  await click('权限管理');
  await text(employeeName);
  await click('停用');
  await click('确认停用');
  await until(() => heldWrite, 'The pending roster write must reach the backend');
  await click('网关治理'); await click('上游路由');
  await text('读取失败');
  await until(() => canceled.has('PATCH /api/admin/employees/e1'), 'Leaving the page must abort its in-flight roster write');
  heldWrite(json(401, {}));
  await click('权限管理');
  await text(employeeName);
  console.log('PASS: route change cancels an in-flight write and a late 401 cannot expire the active shell.');

  canceled.delete('GET /api/admin/departments');
  holdDepartment = true; unauthorizedRoster = true; signedIn = false;
  await click('刷新名册');
  await text('管理会话已过期');
  await wait('!!document.querySelector("form [name=username]")', 'A current 401 must return to the login form');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.equal(await js('document.body.innerText.includes("先前会话的员工")'), false);
  await until(() => canceled.has('GET /api/admin/departments'), 'A roster 401 must abort the simultaneous department request');
  const beforeGuestHistory = requests.length;
  await js('history.back(); void 0');
  await wait('location.hash === "#/gateway"', 'Back must restore the previous hash while signed out');
  await js('history.forward(); void 0');
  await wait('location.hash === "#/employees"', 'Forward must restore the roster hash while signed out');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.equal(await js('document.body.innerText.includes("先前会话的员工")'), false);
  assert.equal(requests.length, beforeGuestHistory, 'History cannot reload protected data after session expiry');
  holdDepartment = false; unauthorizedRoster = false; role = 'admin'; employeeName = '新会话的员工';
  await fill('username', 'superadmin'); await fill('password', 'fixture-only');
  await click('进入工作台');
  await text(employeeName);
  assert.deepEqual(await menu(), businessMenus, 'Neither username nor role on the login response can grant settings access');
  heldDepartment(json(401, {}));
  assert.equal(await js('document.body.innerText.includes("先前会话的员工")'), false);
  await text(employeeName);
  console.log('PASS: a current 401 aborts sibling requests and discards old data before another account signs in.');

  const beforeBusinessReads = requests.length;
  const unavailable = async featureMessage => { await text(featureMessage); await text('暂不可用'); };
  await click('平台概览'); await text('无法读取运行指标');
  await text('部门排行暂不可用');
  assert.equal(await js('!!document.querySelector("main table, main svg[role=img]")'), false);
  await click('网关治理'); await click('上游路由'); await text('无法读取固定渠道清单');
  await js('location.hash = "/settings/accounts"; void 0');
  await text('无权限访问');
  assert.equal(await js('document.querySelector("main").innerText.includes("后台账号管理尚未接入")'), false);
  assert.deepEqual(requests.slice(beforeBusinessReads).sort(), [
    'GET /api/admin/calls', 'GET /api/admin/gateway/channels', 'GET /api/admin/overview', 'GET /api/admin/usage', 'GET /api/admin/usage/trend',
  ]);
  const beforeSettingsReload = requests.length;
  console.log('PASS: ordinary admin sees the business menus and direct settings access is denied.');

  const reload = async () => {
    const current = requests.filter(request => request === 'GET /api/admin/auth/me').length;
    win.webContents.reload();
    await until(() => requests.filter(request => request === 'GET /api/admin/auth/me').length > current, 'Refresh must reverify auth/me');
  };
  role = 'superadmin'; await reload(); await unavailable('后台账号管理尚未接入');
  assert.deepEqual(await menu(), [...businessMenus, '系统管理']);
  for (const unknownRole of ['SUPERADMIN', undefined]) {
    role = unknownRole; await reload(); await text('无权限访问');
    assert.deepEqual(await menu(), businessMenus, 'Unknown and omitted roles must not expose settings');
    assert.equal(await js('document.querySelector("main").innerText.includes("后台账号管理尚未接入")'), false);
  }
  assert.ok(requests.slice(beforeSettingsReload).every(request => request === 'GET /api/admin/auth/me'));
  console.log('PASS: revalidation drops superadmin settings when /me is downgraded, unknown, or legacy.');

  allowFeatureReads = true;
  const activeOverviewItem = label => wait(
    `document.querySelector('nav[aria-label="管理后台导航"] [aria-current="page"]')?.textContent.trim() === ${JSON.stringify(label)}`,
    `The active sidebar link should be ${label}`);
  await js('location.hash = "/overview/usage?employeeId=staff%2B%2F42"; void 0');
  await activeOverviewItem('用量详情');
  await click('调用日志'); await activeOverviewItem('调用日志');
  const callHash = '#/overview/calls';
  assert.equal(await js('location.hash'), callHash);
  await js('history.back(); void 0'); await activeOverviewItem('用量详情');
  assert.equal(await js('location.hash'), '#/overview/usage?employeeId=staff%2B%2F42');
  await js('history.forward(); void 0'); await activeOverviewItem('调用日志');
  await reload(); await activeOverviewItem('调用日志');
  assert.equal(await js('location.hash'), callHash);
  console.log('PASS: employee-filtered overview deep links survive browser back, forward, and refresh.');

  await click('权限管理'); await text(employeeName);
  const scrollableTable = 'document.querySelector(\'[role="region"][aria-label="员工名册表格"]\')';
  assert.ok(await js(`${scrollableTable}?.tabIndex === 0`), 'The table scroll region must be keyboard reachable');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
  assert.equal(await js('innerWidth'), 360);
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'));
  assert.ok(await js(`${scrollableTable}.scrollWidth > ${scrollableTable}.clientWidth`), 'Wide rows scroll inside the table, not the page');
  await click('改部门');
  assert.ok(await js(`(() => {
    const {left, right, height} = document.querySelector('select[name="department_id"]').getBoundingClientRect();
    return left >= 16 && right <= document.documentElement.clientWidth - 16 && height >= 32;
  })()`), 'The department selector must be operable at narrow widths');
  console.log('PASS: roster table is keyboard reachable and the department selector fits a narrow viewport.');
};
