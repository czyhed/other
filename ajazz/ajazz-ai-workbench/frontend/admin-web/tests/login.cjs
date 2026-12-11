const assert = require('node:assert/strict');
const { writeFile } = require('node:fs/promises');
const { join } = require('node:path');
const { json, delay } = require('./run.cjs');

module.exports = async ({ win, js, wait, text, fill, click, load, serve, requests, origin }) => {
  const cdp = win.webContents.debugger;
  const viewport = (width, height) => cdp.sendCommand('Emulation.setDeviceMetricsOverride', {
    width, height, deviceScaleFactor:1, mobile:false,
  });
  const key = async (key, windowsVirtualKeyCode) => {
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyDown', key, windowsVirtualKeyCode, ...(key === 'Enter' && {text:'\r'})});
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyUp', key, windowsVirtualKeyCode});
  };
  const screenshot = async name => {
    if (!process.env.ADMIN_TEST_SCREENSHOTS) return;
    const {data} = await cdp.sendCommand('Page.captureScreenshot', {format:'png'});
    await writeFile(join(process.env.ADMIN_TEST_SCREENSHOTS, `${name}.png`), Buffer.from(data, 'base64'));
  };
  let finishCheck, finishLogin;
  const credentials = [];
  const until = async (predicate, description) => {
    for (let i = 0; i < 100; i++) { if (predicate()) return; await delay(20); }
    assert.fail(description);
  };
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (path === '/api/admin/auth/me') return new Promise(resolve => { finishCheck = resolve; });
    if (path === '/api/admin/auth/login') {
      assert.equal(req.method, 'POST');
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('X-CSRF-Token'), null);
      credentials.push(await req.json());
      return new Promise(resolve => { finishLogin = resolve; });
    }
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  await load();
  await wait('!!document.querySelector("main")', 'Missing application');
  assert.equal(await js('!!document.querySelector("nav")'), false, 'Business navigation must not render while /me is pending');
  await until(() => finishCheck, 'Session check must be requested on startup');
  assert.deepEqual(requests, ['GET /api/admin/auth/me']);
  finishCheck(json(401, {error:{code:'not_authenticated'}}));
  await wait('!!document.querySelector("form [name=username]")', 'A guest should see an account login form');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests, ['GET /api/admin/auth/me'], 'A guest must not issue business requests');
  console.log('PASS: startup session check and global guest gate.');

  await fill('username','fixture'); await fill('password','incorrect');
  await js(`{
    const form = document.querySelector('form');
    form.requestSubmit();
    form.requestSubmit();
  }`);
  await until(() => finishLogin, 'Missing account login request');
  await text('正在登录');
  assert.equal(await js('document.querySelector("form button[type=submit]").disabled'), true);
  finishLogin(json(401, {error:{code:'invalid_credentials'}}));
  await text('账号或密码');
  assert.deepEqual(credentials, [{username:'fixture', password:'incorrect'}], 'A pending login must not submit twice');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests, ['GET /api/admin/auth/me', 'POST /api/admin/auth/login']);
  console.log('PASS: duplicate submission blocked and invalid credentials do not open the admin shell.');

  await fill('username','  '); await fill('password','fixture-only'); await click('进入工作台');
  await until(() => credentials.length === 2, 'Missing account validation request');
  assert.equal(credentials[1].username, '');
  finishLogin(json(422, {error:{code:'invalid_request'}}));
  await text('请核对管理员账号和密码格式');
  assert.equal(await js('document.querySelector("form button[type=submit]").disabled'), false);

  await load();
  await until(() => requests.filter(request => request === 'GET /api/admin/auth/me').length === 2, 'Refreshing must recheck /me');
  finishCheck(json(401, {error:{code:'not_authenticated'}}));
  cdp.attach('1.3');
  await viewport(1930, 815);
  await js(`{
    const RealDate = Date;
    let testTime = new Date(2026, 11, 5, 16, 58).getTime();
    window.advanceTestClock = ms => { testTime += ms; };
    window.Date = class extends RealDate {
      constructor(...args) { super(...(args.length ? args : [testTime])); }
      static now() { return testTime; }
    };
    void 0;
  }`);
  await text('12月5日星期六'); await text('16:58');
  await wait('!!document.querySelector("form")', 'Account form should be visible');
  assert.deepEqual(await js('[innerWidth, innerHeight]'), [1930,815]);
  assert.equal(await js('document.querySelector("[name=username]").value'), '');
  const artLoads = await js(`(async () => {
    const emblem = document.querySelector('.login-emblem img');
    const image = new Image();
    const background = getComputedStyle(document.querySelector('main')).backgroundImage;
    image.src = background.match(/url\\("(.+)"\\)/)?.[1] ?? '';
    try { await Promise.all([emblem.decode(), image.decode()]); } catch { return false; }
    return emblem.naturalWidth >= 50 && image.naturalWidth === 1930 && image.naturalHeight === 815;
  })()`);
  assert.ok(artLoads, 'The bundled emblem and reference-size background must load');
  await screenshot('login-1930x815');

  await viewport(360, 740);
  assert.deepEqual(await js('[innerWidth, document.documentElement.scrollWidth]'), [360,360]);
  const readable = await js(`(() => {
    const input = document.querySelector('[name=username]');
    const box = input.getBoundingClientRect();
    return box.left >= 16 && box.right <= innerWidth - 16 && box.height >= 44 &&
      parseFloat(getComputedStyle(input).fontSize) >= 16 && !!input.getAttribute('aria-label');
  })()`);
  assert.ok(readable, 'Narrow account field must fit the viewport and be readable and labelled');
  await screenshot('login-360x740');
  await js('window.advanceTestClock(60_000)'); await text('16:59');
  await js('document.querySelector("[role=tab][aria-selected=true]").focus()');
  await key('ArrowRight', 39); await text('钉钉扫码暂未开放');
  assert.deepEqual(requests, ['GET /api/admin/auth/me', 'POST /api/admin/auth/login', 'POST /api/admin/auth/login', 'GET /api/admin/auth/me']);
  await key('ArrowLeft', 37);

  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  win.setContentSize(390, 844);
  await wait('innerWidth === 390 && innerHeight === 844', 'Expected a 390×844 native window');
  win.webContents.setZoomFactor(1.25);
  await wait('innerWidth === 312', '125% browser zoom must produce a 312px viewport');
  const zoomLayout = () => js(`({viewport: innerWidth, clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth, clientHeight: document.documentElement.clientHeight,
    scrollHeight: document.documentElement.scrollHeight,
    cardLeft: document.querySelector('.login-card').getBoundingClientRect().left,
    cardRight: document.querySelector('.login-card').getBoundingClientRect().right,
    overflow: [...document.querySelectorAll('main, main *')].filter(el =>
      el.getBoundingClientRect().right > document.documentElement.clientWidth).map(el => el.className || el.tagName)})`);
  const assertFits = layout => assert.ok(layout.scrollWidth <= layout.clientWidth && layout.cardLeft >= 16 &&
    layout.cardRight <= layout.clientWidth - 16, `Login must fit with its gutters at 125% browser zoom: ${JSON.stringify(layout)}`);
  const zoomed = await zoomLayout();
  assertFits(zoomed);

  win.setContentSize(390, 600);
  await wait('innerHeight === 480', 'Expected a shorter zoomed viewport');
  const withVerticalScroll = await zoomLayout();
  assert.ok(withVerticalScroll.scrollHeight > withVerticalScroll.clientHeight, 'Short login should allow vertical scrolling');
  assertFits(withVerticalScroll);
  win.webContents.setZoomFactor(1);
  await wait('innerWidth === 390', 'Default browser zoom must be restored');
  await viewport(360, 740);
  console.log(`PASS: 125% login zoom fits at 390×844 (${zoomed.scrollWidth}/${zoomed.clientWidth}px) ` +
    `and with vertical scrolling at 390×600 (${withVerticalScroll.scrollWidth}/${withVerticalScroll.clientWidth}px).`);

  await key('Tab', 9);
  assert.equal(await js('document.activeElement.name'), 'username');
  assert.ok(await js('parseFloat(getComputedStyle(document.activeElement.parentElement).outlineWidth) >= 2'), 'Keyboard focus must be visible on the account field');
  await fill('username','fixture'); await key('Tab', 9);
  assert.equal(await js('document.activeElement.name'), 'password');
  await fill('password','fixture-only');
  await click('显示密码');
  assert.equal(await js('document.querySelector("[name=password]").type'), 'text');
  await click('隐藏密码');
  await js('document.querySelector("[name=password]").focus()');
  await key('Enter', 13);
  await until(() => credentials.length === 3, 'Enter must submit account login');
  assert.deepEqual(credentials[2], {username:'fixture', password:'fixture-only'});
  finishLogin(json(200, {csrf_token:'test-csrf'}));
  await until(() => requests.filter(request => request === 'GET /api/admin/auth/me').length === 3, 'Login must confirm the session with /me');
  assert.equal(await js('!!document.querySelector("nav")'), false, 'Login response alone does not open the admin shell');
  finishCheck(json(200, {csrf_token:'verified-csrf'}));
  await text('平台概览');
  console.log('PASS: live date and clock, desktop/narrow layout, keyboard login, and QR placeholder with no network.');
};
