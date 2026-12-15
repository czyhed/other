const assert = require('node:assert/strict');
const { nativeImage } = require('electron');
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
  const screenshot = async (name, measure = false) => {
    if (!measure && !process.env.ADMIN_TEST_SCREENSHOTS) return;
    const {data} = await cdp.sendCommand('Page.captureScreenshot', {format:'png'});
    const png = Buffer.from(data, 'base64');
    if (process.env.ADMIN_TEST_SCREENSHOTS) await writeFile(join(process.env.ADMIN_TEST_SCREENSHOTS, `${name}.png`), png);
    return png;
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
    if (path === '/api/admin/auth/dingtalk/start') {
      assert.equal(req.method, 'POST');
      assert.equal(req.headers.get('Origin'), origin);
      return json(503, {error:{code:'dingtalk_not_configured'}});
    }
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
  assert.equal(await js('!!document.querySelector(".login-tagline")'), false, 'Login should have no tagline');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests, ['GET /api/admin/auth/me'], 'A guest must not issue business requests');
  console.log('PASS: startup session check and global guest gate.');

  const alertVisible = `(() => {
    const box = document.querySelector('[role=alert]')?.getBoundingClientRect();
    return box && box.height > 0 && box.top >= 0 && box.bottom <= innerHeight;
  })()`;
  win.setContentSize(1280, 750);
  await wait('innerHeight === 750', 'Expected a short desktop window');
  await js(`document.querySelector('form button[type=submit]').focus()`);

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
  assert.ok(await js(alertVisible), 'The entire failed-login notice must be visible at 1280×750');
  assert.equal(await js(`document.activeElement.autocomplete`), 'current-password', 'A failed submit should return focus to the cleared password');
  assert.deepEqual(credentials, [{username:'fixture', password:'incorrect'}], 'A pending login must not submit twice');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests, ['GET /api/admin/auth/me', 'POST /api/admin/auth/login']);
  console.log('PASS: duplicate submission blocked and invalid credentials do not open the admin shell.');

  win.setContentSize(390, 600);
  win.webContents.setZoomFactor(1.25);
  await wait('innerWidth === 312 && innerHeight === 480', 'Expected a short zoomed mobile window');
  await js(`document.querySelector('form button[type=submit]').focus(); window.scrollTo(0, 0)`);

  await fill('username','  '); await fill('password','fixture-only'); await click('进入工作台');
  await until(() => credentials.length === 2, 'Missing account validation request');
  assert.equal(credentials[1].username, '');
  finishLogin(json(422, {error:{code:'invalid_request'}}));
  await text('请核对管理员账号和密码格式');
  assert.ok(await js(alertVisible), 'A wrapped format error must be fully visible at 125% zoom');
  assert.equal(await js('document.activeElement.name'), 'username');
  win.webContents.setZoomFactor(1);
  win.setContentSize(1930, 815);
  await wait('innerWidth === 1930 && innerHeight === 815', 'Restore the reference viewport');
  console.log('PASS: short windows reveal the full login error and restore input focus at 100% and 125%.');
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
  // Measure the live controls against the 1930×815 artwork, allowing for subpixel rounding.
  const positions = await js(`['.login-card', '[role=tablist]', '.login-form .login-field', '.login-form .login-action'].map(selector => {
    const {top, left, width} = document.querySelector(selector).getBoundingClientRect();
    return {top, center: left + width / 2};
  })`);
  const referenceTops = [284, 485, 547, 673];
  assert.ok(positions.every(({top, center}, i) => Math.abs(top - referenceTops[i]) <= 2 && Math.abs(center - 1930 / 2) <= 1),
    `Expected centered card, tabs, account and submit at ${referenceTops}, got ${JSON.stringify(positions)}`);
  // Check the visible ink, since matching CSS boxes can still leave the mark or digits too high or low.
  const desktop = nativeImage.createFromBuffer(await screenshot('login-1930x815', true));
  function inkRows(x, y, width, height) {
    const pixels = desktop.crop({x, y, width, height}).toBitmap();
    const rows = [];
    for (let i = 1; i < pixels.length; i += 4) {
      // Both the red mark and navy clock have low green against the pale background.
      if (pixels[i] < 105) rows.push(y + Math.floor(i / (4 * width)));
    }
    return [rows[0], rows.at(-1)];
  }
  const [markTop, markBottom] = inkRows(928, 310, 74, 78);
  assert.ok(Math.abs(markTop - 316) <= 2 && Math.abs(markBottom - 374) <= 2,
    `Expected the red mark at y=316–374 in the circle, got ${markTop}–${markBottom}`);
  if (process.platform === 'darwin') {
    // Other system fonts have different ascenders and descenders.
    const [top, bottom] = inkRows(790, 130, 350, 120);
    assert.ok(Math.abs(top - 146) <= 2 && Math.abs(bottom - 231) <= 2,
      `Expected clock digits at y=146–231, got ${top}–${bottom}`);
  }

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
  await click('钉钉扫码'); await text('钉钉扫码未配置');
  await screenshot('login-qr-360x740');
  assert.deepEqual(requests, ['GET /api/admin/auth/me', 'POST /api/admin/auth/login', 'POST /api/admin/auth/login', 'GET /api/admin/auth/me', 'POST /api/admin/auth/dingtalk/start']);
  await js('document.querySelector("[role=tab][aria-selected=true]").focus()');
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
  await screenshot('login-390x844-zoom125');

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
  const beforeLimit = requests.length;
  finishLogin(json(429, {error:{code:'login_limited'}}));
  await wait('!!document.querySelector("[role=alert], .login-state [role=status]")', 'Missing account rate limit notice');
  assert.match(await js('document.querySelector("[role=alert], .login-state [role=status]").innerText'), /频繁.*稍后.*重试/);
  assert.ok(await js(alertVisible), 'The retry guidance must fit the narrow viewport');
  assert.equal(await js('document.activeElement.autocomplete'), 'current-password');
  assert.equal(await js('document.activeElement.value'), '');
  assert.equal(await js('document.querySelector("[name=username]").value'), 'fixture');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests.slice(beforeLimit), [], 'Rate limiting must not automatically retry or load business data');
  await fill('password','fixture-only');
  await key('Enter', 13);
  await until(() => credentials.length === 4, 'The administrator can manually retry after a rate limit');
  console.log('PASS: account rate limit gives visible retry guidance and restores focus without opening the shell.');
  finishLogin(json(200, {csrf_token:'test-csrf'}));
  await until(() => requests.filter(request => request === 'GET /api/admin/auth/me').length === 3, 'Login must confirm the session with /me');
  assert.equal(await js('!!document.querySelector("nav")'), false, 'Login response alone does not open the admin shell');
  finishCheck(json(200, {csrf_token:'verified-csrf'}));
  await text('平台概览');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  win.setContentSize(390, 600);
  win.webContents.setZoomFactor(1.25);
  await wait('innerWidth === 312 && innerHeight === 480', 'Expected a zoomed overview');
  await text('无法读取运行指标');
  const [client, scroll] = await js('[document.documentElement.clientWidth, document.documentElement.scrollWidth]');
  assert.equal(scroll, client, 'After login, the overview must fit beside the vertical scrollbar at 125% zoom');
  await screenshot('overview-zoom125');
  win.webContents.setZoomFactor(1);
  console.log('PASS: live date and clock, desktop/narrow layout, keyboard login, and one administrator QR start with a 503 unconfigured response.');
};
