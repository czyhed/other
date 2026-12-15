const assert = require('node:assert/strict');
const { writeFile } = require('node:fs/promises');
const { join } = require('node:path');
const { json, delay } = require('./run.cjs');

const me = '/api/admin/auth/me';
const start = '/api/admin/auth/dingtalk/start';
const cancel = '/api/admin/auth/dingtalk/cancel';
const guest = () => json(401, {error:{code:'not_authenticated'}});
const until = async (predicate, description) => {
  for (let i = 0; i < 100; i++) {
    if (predicate()) return;
    await delay(30);
  }
  assert.fail(description);
};

module.exports = async ({ win, js, wait, text, click, load, serve, requests, origin, returnFromProvider }) => {
  const authorization = 'https://login.dingtalk.com/oauth2/auth?' + new URLSearchParams({
    state:'synthetic-scan', redirect_uri:`${origin}/api/admin/auth/dingtalk/callback`,
  });
  const started = () => {
    const response = json(200, {authorization_url:authorization, expires_in:120});
    response.headers.set('Set-Cookie', 'scan=fixture; HttpOnly; SameSite=Lax; Path=/');
    return response;
  };
  let finishStart, finishCheck, finishCancel;
  let holdReturnCheck = true;
  let navigations = 0;
  returnFromProvider(url => {
    if (url !== authorization) return;
    navigations++;
    return '/admin/?dingtalk=success';
  });
  serve(req => {
    const path = new URL(req.url).pathname;
    if (path === me) {
      if (!holdReturnCheck || !navigations) return guest();
      assert.equal(req.headers.get('Referer'), `${origin}/admin/`, 'Clean the result before checking the session');
      return new Promise(resolve => { finishCheck = resolve; });
    }
    if (path === start) {
      assert.equal(req.method, 'POST');
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('X-CSRF-Token'), null);
      return new Promise(resolve => { finishStart = resolve; });
    }
    if (path === cancel) {
      assert.equal(req.method, 'POST');
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('Cookie'), 'scan=fixture');
      return new Promise(resolve => { finishCancel = resolve; });
    }
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });

  await load('/admin/');
  await text('账号登录');
  await js(`{
    const tab = document.querySelector('#login-tab-qr');
    tab.click();
    tab.click();
  }`);
  await until(() => finishStart, 'Selecting the DingTalk tab must POST to the administrator start endpoint');
  await text('正在发起钉钉扫码');
  assert.deepEqual(requests, [`GET ${me}`, `POST ${start}`], 'Repeated activation must share one attempt');
  finishStart(started());
  await until(() => finishCheck, 'The same webContents must navigate to the official provider and recheck /me on return');
  await text('正在校验管理会话');
  assert.equal(await js('location.search'), '');
  assert.equal(await js('!!document.querySelector("nav, form")'), false, 'No shell or password challenge while checking the callback');
  finishCheck(json(200, {csrf_token:'fixture-csrf', role:'admin'}));
  await text('平台概览');
  assert.equal(await js('!!document.querySelector("form[aria-label=管理员登录]")'), false);
  assert.equal(navigations, 1);
  console.log('PASS: one same-origin start, same-tab provider navigation, clean return, and /me opens the shell without an account password.');

  holdReturnCheck = false;
  finishStart = undefined;
  await load('/admin/');
  await click('钉钉扫码');
  await until(() => finishStart, 'Missing start for tab switch');
  await click('账号登录');
  assert.equal(await js('document.querySelector("form button[type=submit]").disabled'), true,
    'Account login must wait for the in-flight scan and cancellation');
  assert.equal(requests.includes(`POST ${cancel}`), false, 'Cancel must wait for the start cookie');
  finishStart(started());
  await until(() => finishCancel, 'Switching tabs must cancel the late start');
  assert.equal(navigations, 1, 'A late start must not navigate after switching tabs');
  finishCancel(new Response(null, {status:204}));
  await text('已取消钉钉扫码');
  assert.equal(await js('document.querySelector("form button[type=submit]").disabled'), false);
  console.log('PASS: switching tabs suppresses the late navigation and cancels with the start cookie before enabling account login.');

  finishStart = undefined;
  await load('/admin/');
  await js(`{
    const schedule = window.setTimeout;
    let accelerated = false;
    window.setTimeout = (fn, ms, ...args) => {
      if (!accelerated && ms === 120_000) {
        accelerated = true;
        return schedule(fn, 250, ...args);
      }
      return schedule(fn, ms, ...args);
    };
    void 0;
  }`);
  await click('钉钉扫码');
  await until(() => finishStart, 'Missing start for timeout');
  await text('钉钉扫码已过期');
  const lateStart = finishStart;
  finishStart = undefined;
  await click('重试扫码');
  await until(() => finishStart, 'An expired start must allow a fresh POST');
  lateStart(started());
  await text('正在发起钉钉扫码');
  assert.equal(navigations, 1, 'A timed out response must never navigate');
  finishStart(json(503, {error:{code:'upstream_unavailable'}}));
  await text('钉钉扫码暂不可用');
  console.log('PASS: a pending start expires, retry makes a fresh request, and the old response cannot navigate.');

  finishStart = undefined;
  await click('重试扫码');
  await until(() => finishStart, 'Missing start before leaving the page');
  // Keep the renderer alive to model a page saved in the browser back-forward cache.
  await js('window.dispatchEvent(new PageTransitionEvent("pagehide", {persisted:true}))');
  finishStart(started());
  await js('window.dispatchEvent(new PageTransitionEvent("pageshow", {persisted:true}))');
  await text('钉钉扫码已过期');
  assert.equal(navigations, 1, 'A page restored from history must ignore a start from before it was left');
  console.log('PASS: the page lifecycle invalidates old starts before a history restore.');

  finishStart = finishCancel = undefined;
  await load('/admin/');
  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390, height:844, deviceScaleFactor:1, mobile:false});
  const key = async (key, windowsVirtualKeyCode) => {
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyDown', key, windowsVirtualKeyCode,
      ...(key === 'Enter' && {text:'\r'})});
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyUp', key, windowsVirtualKeyCode});
  };
  await text('账号登录');
  await js('document.querySelector("#login-tab-account").focus()');
  await key('ArrowRight', 39);
  await until(() => finishStart, 'The arrow key must start the scan');
  assert.equal(await js('document.activeElement.id'), 'login-tab-qr');
  await key('Tab', 9);
  await key('Tab', 9);
  assert.equal(await js('document.activeElement.textContent'), '取消扫码');
  assert.ok(await js(`(() => {
    const box = document.activeElement.getBoundingClientRect();
    return innerWidth === 390 && document.documentElement.scrollWidth === 390 &&
      box.left >= 16 && box.right <= 374 && box.height >= 44 &&
      parseFloat(getComputedStyle(document.activeElement).outlineWidth) >= 2;
  })()`), 'The keyboard cancel action must be visible and fit a 390px viewport');
  const screenshot = async name => {
    if (!process.env.ADMIN_TEST_SCREENSHOTS) return;
    const {data} = await cdp.sendCommand('Page.captureScreenshot', {format:'png'});
    await writeFile(join(process.env.ADMIN_TEST_SCREENSHOTS, `${name}.png`), Buffer.from(data, 'base64'));
  };
  await screenshot('qr-waiting-390x844');
  await key('Enter', 13);
  await text('正在取消钉钉扫码');
  finishStart(started());
  await until(() => finishCancel, 'Keyboard cancellation must POST after start completes');
  finishCancel(json(200, {error:{message:'private-cancel-error'}}));
  await text('未能确认取消钉钉扫码');
  assert.equal(await js('document.body.innerText.includes("已取消钉钉扫码")'), false);
  assert.equal(await js('document.body.innerText.includes("private-cancel-error")'), false);
  assert.equal(await js('document.activeElement.textContent'), '重试扫码', 'Keyboard focus stays on the scan action after cancel settles');
  assert.equal(navigations, 1);
  await screenshot('qr-cancel-unconfirmed-390x844');
  console.log('PASS: 390px layout and keyboard cancellation, with only a 204 accepted as confirmed.');

  const beforeLimit = requests.length;
  finishStart = undefined;
  await key('Enter', 13);
  await until(() => finishStart, 'Missing scan start before rate limit');
  finishStart(json(429, {error:{code:'login_limited'}}));
  await wait('document.activeElement.textContent === "重试扫码"', 'Rate limiting must preserve keyboard retry focus');
  assert.match(await js('document.querySelector("#login-panel-qr [role=status]").innerText'), /频繁.*稍后.*重试/);
  assert.equal(await js('document.documentElement.scrollWidth'), 390);
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests.slice(beforeLimit), [`POST ${start}`]);
  assert.equal(navigations, 1);
  finishStart = undefined;
  await key('Enter', 13);
  await until(() => finishStart, 'Manual retry must start a new scan after rate limiting');
  finishStart(json(503, {error:{code:'upstream_unavailable'}}));
  await text('钉钉扫码暂不可用');
  console.log('PASS: limited QR sign-in gives retry guidance and keeps focus on manual retry without navigating.');

  for (const [result, message] of [
    ['success', '未能确认钉钉扫码的管理会话'],
    ['denied', '钉钉扫码未获后台登录权限'],
    ['expired', '钉钉扫码已过期'],
    ['unavailable', '钉钉扫码暂不可用'],
  ]) {
    const before = requests.length;
    await load(`/admin/?dingtalk=${result}`);
    await text(message);
    assert.equal(await js('location.search'), '');
    assert.equal(await js('!!document.querySelector("nav") || !document.querySelector("#login-panel-account").hidden'), false);
    assert.deepEqual(requests.slice(before), [`GET ${me}`], 'A result without a verified session must never log in or start another scan');
    if (result === 'denied') await screenshot('qr-denied-390x844');
  }
  console.log('PASS: unverified success, unauthorized identity, expired/replayed attempt and unavailable results remain gated by /me.');

  finishStart = undefined;
  await click('重试扫码');
  await until(() => finishStart, 'Missing start before validating the redirect destination');
  const employeeAuthorization = new URL(authorization);
  employeeAuthorization.searchParams.set('redirect_uri', `${origin}/api/workbench/auth/callback`);
  finishStart(json(200, {authorization_url:employeeAuthorization.href, expires_in:120}));
  await text('钉钉扫码暂不可用');
  assert.equal(navigations, 1);
  assert.equal(await js('localStorage.length + sessionStorage.length'), 0, 'The scan does not persist authorization material');
  console.log('PASS: an official-provider URL carrying an employee callback is rejected locally.');

  // Another tab signed in while this scan was pending. The old callback cannot identify that session.
  const beforeReturn = requests.length;
  holdReturnCheck = true;
  finishCheck = undefined;
  await load('/admin/?dingtalk=expired');
  await until(() => finishCheck, 'A stale scan must still check the current session');
  assert.equal(await js('location.search'), '');
  assert.equal(await js('!!document.querySelector("nav, form")'), false);
  finishCheck(json(200, {csrf_token:'fixture-current', role:'superadmin'}));
  await wait('!!document.querySelector("nav, .login-state button")', 'Missing outcome for stale scan');
  assert.equal(await js('!!document.querySelector("nav")'), false, 'An expired scan must not open another tab’s session automatically');
  await text('钉钉扫码已过期');
  await text('已有管理会话');
  assert.equal(await js('document.body.innerText.includes("请重新发起")'), false, 'Do not suggest a new scan when the only action is to continue');
  assert.equal(await js('document.body.innerText.includes("超级管理员")'), false);
  assert.deepEqual(requests.slice(beforeReturn), [`GET ${me}`], 'Do not load data, log out or restart the failed scan');
  finishCheck = undefined;
  await click('继续使用当前会话');
  await until(() => finishCheck, 'Continuing must revalidate the current session');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests.slice(beforeReturn), [`GET ${me}`, `GET ${me}`]);
  finishCheck(json(200, {csrf_token:'fixture-rechecked', role:'admin'}));
  await text('平台概览');
  assert.equal(await js('document.body.innerText.includes("超级管理员")'), false);
  console.log('PASS: a stale scan keeps the existing session private until explicit continuation and a fresh /me.');

  const beforeDenied = requests.length;
  finishCheck = undefined;
  await load('/admin/?dingtalk=denied');
  await until(() => finishCheck, 'Missing session check after denied scan');
  finishCheck(json(503, {}));
  finishCheck = undefined;
  await click('重试');
  await until(() => finishCheck, 'Retry must check the session again');
  finishCheck(json(200, {csrf_token:'fixture-current', role:'admin'}));
  await wait('!!document.querySelector("nav, .login-state button")', 'Missing outcome after session retry');
  assert.equal(await js('!!document.querySelector("nav")'), false, 'Retrying /me must not discard a failed scan');
  await text('钉钉扫码未获后台登录权限');
  finishCheck = undefined;
  await click('继续使用当前会话');
  await until(() => finishCheck, 'Missing session check before continuing');
  finishCheck(guest());
  await text('钉钉扫码未获后台登录权限');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.deepEqual(requests.slice(beforeDenied), [`GET ${me}`, `GET ${me}`, `GET ${me}`]);
  console.log('PASS: a session retry preserves the denied scan and a later 401 prevents access.');
};
