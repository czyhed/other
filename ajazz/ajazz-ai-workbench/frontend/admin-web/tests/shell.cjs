const assert = require('node:assert/strict');
const { json, delay } = require('./run.cjs');

// Freeze renderer timeouts only. Network events, hash navigation and paints remain live.
function installClock() {
  const {setTimeout, clearTimeout} = window;
  const pending = new Map();
  let now = 0, id = 0;
  window.setTimeout = (callback, ms = 0, ...args) => {
    pending.set(--id, {due:now + ms, run:() => callback(...args)});
    return id;
  };
  window.clearTimeout = handle => { if (!pending.delete(handle)) clearTimeout(handle); };
  window.shellClock = {
    advance(ms) {
      now += ms;
      for (const [handle, timer] of pending) {
        if (timer.due <= now) { pending.delete(handle); timer.run(); }
      }
      return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    },
    restore() {
      Object.assign(window, {setTimeout, clearTimeout});
      delete window.shellClock;
    },
  };
}

module.exports = async ({ win, js, text, wait, click, fill, origin, serve, requests }) => {
  let role = 'superadmin', signedIn = true;
  let unauthorizedRoster = false, heldDepartment, holdDepartment = false, heldWrite;
  let employeeName = '先前会话的员工', allowFeatureReads = false;
  let delayedPagePath, releasePage;
  const csrf = 'shell-' + 'csrf';
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (req.method === 'GET' && path === delayedPagePath) {
      return new Promise(resolve => { releasePage = () => resolve(json(503, {})); });
    }
    if (path === '/api/admin/auth/me') return signedIn ? json(200, {csrf_token:csrf, role}) : json(401, {});
    if (path === '/api/admin/accounts' && role === 'superadmin' && req.method === 'GET') {
      return json(503, {error:{code:'admin_accounts_unavailable'}});
    }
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
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/gateway/channels', '/api/admin/gateway/policy', '/api/admin/usage',
      '/api/admin/usage/trend', '/api/admin/calls', '/api/admin/gateway/masking/summary', '/api/admin/gateway/masking/records'].includes(path)) {
      return json(503, {});
    }
    // The shell checks route identity, not data loading inside the independently replaced entries.
    if (allowFeatureReads && req.method === 'GET' && path.startsWith('/api/admin/')) return json(503, {});
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  const load = (hash = '') => win.loadURL(origin + '/' + hash);
  const menu = () => js(`[...document.querySelectorAll('nav[aria-label="管理后台导航"] > a')].map(link => link.textContent.trim())`);
  const businessMenus = ['平台概览', '权限管理', '模型管理', '网关治理', 'Skill 管理'];
  await load();
  await text('平台概览');
  const settingsLinks = () => js(`[...document.querySelectorAll('nav [href^="#/settings/accounts"], nav [aria-label="系统设置子导航"] a')]
    .map(link => [link.textContent.trim(), link.getAttribute('href')])`);
  assert.deepEqual(await settingsLinks(), [], 'System settings must be a single sidebar entry');
  assert.deepEqual(await menu(), [...businessMenus, '系统设置']);
  assert.deepEqual(await js(`[...document.querySelectorAll('nav[aria-label="管理后台导航"] > a')].map(link => link.getAttribute('href'))`),
    ['#/overview', '#/employees', '#/models', '#/gateway', '#/skills', '#/settings']);
  assert.deepEqual(await js(`[...document.querySelectorAll('[aria-label="平台概览子导航"] a')].map(link => [link.textContent, link.getAttribute('href')])`),
    [['用量详情', '#/overview/usage'], ['调用日志', '#/overview/calls']]);
  assert.equal(await js(`document.querySelector('.admin-sidebar').innerText.includes('运行概况')`), false);
  assert.ok(await js(`(() => {
    const links = [...document.querySelectorAll('.admin-nav a')];
    const first = links[0].getBoundingClientRect();
    const edge = document.querySelector('.admin-sidebar').getBoundingClientRect().right;
    return links.every(link => { const box = link.getBoundingClientRect(); return !!link.querySelector('svg')
      && Math.abs(box.left - first.left) < 1 && Math.abs(box.right - first.right) < 1 && edge - box.right >= 14; });
  })()`), 'All sidebar links need icons, aligned edges and consistent right spacing');
  assert.ok(await js(`parseFloat(getComputedStyle(document.querySelector('.admin-main')).paddingRight) >= 16`));
  console.log('PASS: overview is the direct entry; report links have icons and all sidebar links align with right spacing.');

  const brand = () => js(`(() => {
    const brand = document.querySelector('.admin-brand');
    const logo = brand?.querySelector('img');
    return {name: brand?.textContent, logo: logo?.getAttribute('src'), visible: !!brand?.checkVisibility(),
      loaded: !!logo?.complete && logo.naturalWidth > 0};
  })()`);
  await wait('document.querySelector(".admin-brand img")?.naturalWidth > 0', 'Brand logo must load');
  const originalBrand = await brand();
  assert.equal(originalBrand.name, 'AJAZZAI 管理后台');
  assert.equal(originalBrand.visible, true);
  const navigationLayout = () => js(`(() => {
    const nodes = [...document.querySelectorAll('.admin-nav a, .admin-nav-heading')];
    return nodes.map(node => { const box = node.getBoundingClientRect();
      return {text:node.textContent.trim(), x:box.x, y:box.y, width:box.width, height:box.height}; });
  })()`);
  const originalNavigation = await navigationLayout();
  assert.deepEqual(originalNavigation.filter(row => ['运营', '管理', '平台管理', '系统'].includes(row.text)).map(row => row.text),
    ['运营', '管理', '系统']);
  const mainWidth = () => js(`document.querySelector('.admin-main').getBoundingClientRect().width`);
  const contentWidth = await mainWidth();
  const headingLayout = () => js(`(() => {
    const title = document.querySelector('.admin-topbar h1');
    const content = document.querySelector('.admin-content');
    const style = getComputedStyle(title);
    return [title.getBoundingClientRect().top, title.getBoundingClientRect().left,
      content.getBoundingClientRect().top, content.getBoundingClientRect().left,
      style.fontSize, style.fontWeight, style.fontFamily];
  })()`);
  const originalHeading = await headingLayout();
  await js(`document.querySelector('.admin-content').style.minHeight = '200vh'`);
  assert.equal(await mainWidth(), contentWidth, 'A long report must not narrow the content when the scrollbar appears');
  await js(`document.querySelector('.admin-content').style.removeProperty('min-height')`);
  await js(`(${installClock})()`);
  allowFeatureReads = true;
  const progress = `[...document.querySelectorAll('main [aria-busy=true] [role=status]')].some(node =>
    node.getBoundingClientRect().height > 0 && node.innerText.includes('正在加载'))`;
  for (const [label, path, error] of [
    ['模型管理', '/api/admin/employees', '无法加载员工名单'],
    ['用量详情', '/api/admin/usage', '读取失败'],
  ]) {
    delayedPagePath = path;
    releasePage = undefined;
    await click(label);
    for (let n = 0; !releasePage && n < 100; n++) await delay(10);
    assert.ok(releasePage, `${label} must start a fresh read`);
    try {
      await js('window.shellClock.advance(399)');
      assert.equal(await js(`!!document.querySelector('main .data-state-loading')`), false, `${label} must not flash a loading card`);
      assert.equal(await js(progress), false, `${label} must hide compact progress at 399 ms`);
      await js('window.shellClock.advance(1)');
      await wait(progress, `${label} must show compact progress at 400 ms`);
    } finally {
      delayedPagePath = undefined;
      releasePage();
    }
    await text(error);
    assert.equal(await js(`document.querySelector('main').innerText.includes('正在加载')`), false, `${label} must clear progress on failure`);
  }
  await js('window.shellClock.restore()');
  console.log('PASS: model and usage progress stays hidden at 399 ms, appears at 400 ms and clears on failure.');
  for (const label of ['模型管理', '网关治理', 'Skill 管理', '系统设置', '用量详情', '调用日志', '权限管理', '平台概览']) {
    await click(label);
    await wait(`document.querySelector('.admin-nav [aria-current="page"]')?.textContent.trim() === ${JSON.stringify(label)}`, 'Menu must activate');
    assert.deepEqual(await brand(), originalBrand, `${label} must preserve the visible AJAZZ name and logo`);
    assert.deepEqual(await navigationLayout(), originalNavigation, `${label} shifted or renamed sidebar items`);
    assert.equal(await mainWidth(), contentWidth, `${label} changed the available content width`);
    const title = label;
    if (title === '系统设置') {
      assert.equal(await js('location.hash'), '#/settings');
      assert.equal(await js(`document.querySelectorAll('nav [aria-current="page"]').length`), 1);
      await text('后台账号管理暂不可用');
      assert.equal(await js(`document.querySelector('main h2').textContent`), '后台管理员');
    }
    assert.equal(await js(`document.querySelector('main h1').textContent`), title);
    assert.equal(await js(`[...document.querySelectorAll('main h2')].some(node => node.textContent === ${JSON.stringify(title)})`), false);
    assert.deepEqual(await headingLayout(), originalHeading, `${label} moved the title or the start of page content`);
  }
  allowFeatureReads = false;
  console.log('PASS: all desktop menus preserve the same visible AJAZZ name and loaded logo.');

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

  const beforeSettings = requests.length;
  await js('location.hash = "/settings"; void 0'); await text('无权限访问');
  assert.deepEqual(await menu(), businessMenus);
  assert.equal(await js(`!!document.querySelector('nav a[href^="#/settings"], main table, main #admin-title')`), false);
  assert.deepEqual(requests.slice(beforeSettings), [], 'The settings parent must not request accounts for an ordinary admin');
  const beforeBusinessReads = requests.length;
  const unavailable = async featureMessage => { await text(featureMessage); await text('暂不可用'); };
  await click('平台概览'); await text('无法读取运行指标');
  await text('部门排行暂不可用');
  assert.equal(await js('!!document.querySelector("main table, main svg[role=img]")'), false);
  await click('网关治理'); await text('脱敏观测暂不可用'); await text('脱敏请求暂不可用');
  await click('上游路由'); await text('无法读取固定渠道清单');
  await js('location.hash = "/settings/accounts"; void 0');
  await text('无权限访问');
  assert.equal(await js('!!document.querySelector(\'table[aria-label="普通管理员名单"]\')'), false);
  assert.deepEqual(requests.slice(beforeBusinessReads).sort(), [
    'GET /api/admin/calls', 'GET /api/admin/gateway/channels', 'GET /api/admin/gateway/masking/records', 'GET /api/admin/gateway/masking/summary',
    'GET /api/admin/overview', 'GET /api/admin/usage', 'GET /api/admin/usage/trend',
  ]);
  const beforeSettingsReload = requests.length;
  console.log('PASS: ordinary admin sees five menus and neither settings address can load accounts.');

  const reload = async () => {
    const current = requests.filter(request => request === 'GET /api/admin/auth/me').length;
    win.webContents.reload();
    await until(() => requests.filter(request => request === 'GET /api/admin/auth/me').length > current, 'Refresh must reverify auth/me');
  };
  role = 'superadmin'; await reload(); await unavailable('后台账号管理暂不可用');
  assert.deepEqual(await menu(), [...businessMenus, '系统设置']);
  for (const unknownRole of ['SUPERADMIN', undefined]) {
    role = unknownRole; await reload(); await text('无权限访问');
    assert.deepEqual(await menu(), businessMenus, 'Unknown and omitted roles must not expose settings');
    assert.equal(await js('!!document.querySelector(\'table[aria-label="普通管理员名单"]\')'), false);
  }
  assert.deepEqual(requests.slice(beforeSettingsReload), [
    'GET /api/admin/auth/me', 'GET /api/admin/accounts', 'GET /api/admin/auth/me', 'GET /api/admin/auth/me',
  ], 'Only the verified superadmin loads accounts; unknown and legacy roles never do');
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
  await click('模型管理'); await activeOverviewItem('模型管理');
  assert.deepEqual(await brand(), originalBrand, 'At 360px the active menu must preserve the visible brand');
  console.log('PASS: the AJAZZ brand stays visible when switching to a management page at 360px.');
  role = 'superadmin';
  await win.loadURL(origin + '/?narrow#/settings'); await unavailable('后台账号管理暂不可用');
  await js('location.hash = "/settings/accounts"; void 0');
  await activeOverviewItem('系统设置');
  assert.deepEqual(await settingsLinks(), []);
  assert.equal(await js('location.hash'), '#/settings/accounts');
  await unavailable('后台账号管理暂不可用');
  await wait('document.querySelector(".admin-brand img")?.naturalWidth > 0', 'Settings brand logo must load');
  assert.equal(await js('innerWidth'), 360);
  assert.deepEqual(await brand(), originalBrand);
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'));
  console.log('PASS: the legacy settings URL keeps the single active settings entry and fits at 360px.');
};
