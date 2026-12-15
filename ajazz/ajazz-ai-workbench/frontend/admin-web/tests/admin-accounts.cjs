const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const {resolve} = require('node:path');
const {delay, json} = require('./run.cjs');

const accountPath = '/api/admin/accounts';
const settings = '#/settings/accounts';
const csrf = 'synthetic-account-csrf';
const account = (username, index) => ({id:`1d51ac0f-0960-474d-a1b8-${String(index).padStart(12, '0')}`,
  username, role:'admin', enabled:true, dingtalk_bound:false, generation:1});
const failure = (status, code) => json(status, {error:{code}});

module.exports = async ({win, origin, serve, text, click, fill, js, wait, requests}) => {
  let role = 'admin', createCount = 0, createFailure, accountWrite, writeFailure, readFailure;
  const changes = [];
  const initialCredential = 'Synthetic initial account credential';
  const replacementCredential = 'Synthetic replacement account credential';
  const stableId = 'synthetic-verified-enterprise+unionId';
  const browserMessages = [];
  win.webContents.on('console-message', event => browserMessages.push(event.message));
  let releaseCreate;
  const createHeld = new Promise(resolve => { releaseCreate = resolve; });
  const accounts = Array.from({length:11}, (_, index) => account(`operator-${String(index + 1).padStart(2, '0')}`, index + 1));
  serve(async req => {
    const url = new URL(req.url);
    if (url.pathname === '/api/admin/auth/me') return json(200, {csrf_token:csrf, role});
    if (url.pathname === '/api/admin/overview' || url.pathname === '/api/admin/usage' ||
      url.pathname === '/api/admin/usage/trend' || url.pathname === '/api/admin/calls') return failure(503, 'unavailable');
    if (url.pathname !== accountPath && !url.pathname.startsWith(accountPath + '/')) {
      throw Error(`Unexpected account request: ${req.method} ${url.pathname}`);
    }
    if (role !== 'superadmin') return failure(403, 'admin_forbidden');
    if (url.pathname !== accountPath) {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      assert.equal(url.search, '');
      const [, id, action] = url.pathname.slice(accountPath.length).split('/');
      const row = accounts.find(value => value.id === id);
      assert.ok(row, 'A write addresses an existing ordinary account by UUID');
      const body = await req.json();
      changes.push({method:req.method, id, action, generation:body.expected_generation});
      if (action === 'reset-credential') {
        assert.equal(req.method, 'POST');
        assert.deepEqual(Object.keys(body).sort(), ['expected_generation', 'password']);
        assert.ok(body.password === replacementCredential, 'The new credential belongs only in the reset body');
      } else if (action === 'dingtalk') {
        assert.equal(req.method, 'PUT');
        assert.deepEqual(Object.keys(body).sort(), ['expected_generation', 'stable_user_id']);
        assert.equal(body.stable_user_id, row.dingtalk_bound ? null : stableId, 'Only the verified identity or null is sent');
      } else {
        assert.equal(req.method, 'PATCH');
        assert.deepEqual(Object.keys(body).sort(), ['enabled', 'expected_generation']);
        assert.equal(typeof body.enabled, 'boolean');
      }
      if (accountWrite) return accountWrite;
      if (writeFailure) return writeFailure();
      if (body.expected_generation !== row.generation) return failure(409, 'stale_generation');
      if (!action) row.enabled = body.enabled;
      if (action === 'dingtalk') row.dingtalk_bound = body.stable_user_id !== null;
      row.generation++;
      return json(200, row);
    }
    if (req.method === 'POST') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      assert.equal(url.search, '');
      const body = await req.json();
      assert.deepEqual(Object.keys(body).sort(), ['password', 'username']);
      assert.equal(body.username, createCount < 2 ? 'new-operator' : 'operator-55a');
      assert.ok(body.password === initialCredential, 'The credential is sent verbatim only in the private write body');
      createCount++;
      if (createFailure) return createFailure();
      await createHeld;
      const created = account(body.username, accounts.length + 1);
      accounts.push(created);
      accounts.sort((a, b) => a.username.localeCompare(b.username));
      return json(201, created);
    }
    assert.equal(req.method, 'GET');
    const page = Number(url.searchParams.get('page') ?? 1), size = Number(url.searchParams.get('page_size') ?? 50);
    assert.ok(page >= 1 && size >= 1 && size <= 100, 'Pagination queries the verified list interface');
    const items = accounts.slice((page - 1) * size, page * size);
    return readFailure?.(page, items) ?? json(200, {items, total:accounts.length});
  });
  let navigation = 0;
  const load = () => win.loadURL(`${origin}/?visit=${++navigation}${settings}`);
  await load(); await text('无权限访问');
  assert.ok(!requests.some(entry => entry.includes(accountPath)), 'An ordinary administrator does not request accounts');
  assert.ok(!await js('document.querySelector("main").innerText.includes("operator-01")'));

  role = 'superadmin';
  await load(); await text('operator-01');
  await text('已启用'); await text('未绑定');
  assert.ok(!await js('document.querySelector("main").innerText.includes("operator-11")'), 'The first page does not show the next page’s account');
  await click('下一页'); await text('operator-11');
  assert.ok(!await js('document.querySelector("main").innerText.includes("operator-01")'), 'The second page replaces the prior rows');
  await click('上一页'); await text('operator-01');
  await click('下一页'); await text('operator-11');
  console.log('PASS: ordinary direct access makes no accounts request; superadmin reads real paginated account states.');

  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390, height:740, deviceScaleFactor:1, mobile:false});
  await js(`Array.from(document.querySelectorAll('button')).find(el => el.textContent.trim() === '新建管理员')?.focus()`);
  await click('新建管理员');
  const dialog = 'document.querySelector("dialog[open]")';
  assert.ok(await js(`${dialog}.contains(document.activeElement)`), 'The native modal moves focus inside');
  const geometry = await js(`(() => {
    const input = ${dialog}.querySelector('input[type="password"]');
    const {left,right,height} = input.getBoundingClientRect();
    const {clientWidth,scrollWidth} = document.documentElement;
    return {left,right,height,clientWidth,scrollWidth,viewport:innerWidth,labels:input.labels.length};
  })()`);
  assert.ok(geometry.viewport === 390 && geometry.scrollWidth === geometry.clientWidth && geometry.left >= 16 &&
    geometry.right <= geometry.clientWidth - 16 && geometry.height >= 32 && geometry.labels === 1,
    `A labeled credential input and the page fit at 390px: ${JSON.stringify(geometry)}`);
  assert.ok(!await js(`${dialog}.querySelector('select, input[name=role]')`), 'The create dialog cannot promote an account');
  await fill('username', 'new-operator');
  await fill('password', initialCredential);
  const create = 'document.querySelector("dialog button[type=submit]")';
  await js(`${create}.click(); ${create}.click(); void 0`);
  await wait(`${create}.disabled`, 'The create button blocks duplicate submits while the request is pending');
  assert.ok(await js(`${dialog}.querySelector('input[type="password"]').value === ''`), 'The password is cleared before the response');
  releaseCreate();
  await wait(`!${dialog}`, 'Creation completes before checking the sorted page');
  assert.equal(await js(`document.querySelector('tbody th')?.textContent`), 'new-operator', 'Creation from page 2 shows the new account on sorted page 1');
  await text('第 1 / 2 页'); await text('已创建并回读账号');
  assert.equal(createCount, 1);
  const createIndex = requests.indexOf(`POST ${accountPath}`);
  assert.ok(requests.indexOf(`GET ${accountPath}`, createIndex + 1) > createIndex, 'Creation is followed by a fresh GET');
  assert.equal(await js('document.activeElement.textContent.trim()'), '新建管理员', 'Closing the dialog restores its opener’s focus');
  const publicContents = await js('location.href + JSON.stringify(localStorage) + JSON.stringify(sessionStorage) + document.body.innerText');
  assert.ok(!publicContents.includes(initialCredential) && !browserMessages.some(message => message?.includes(initialCredential)),
    'The credential never leaks to the URL, browser storage, UI or console');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  console.log('PASS: one role-fixed create, immediate credential cleanup, server readback and focused 390px dialog.');

  const target = accounts.find(row => row.username === 'operator-01');
  const targetRow = `Array.from(document.querySelectorAll('tbody tr')).find(row => row.querySelector('th')?.textContent === ${JSON.stringify(target.username)})`;
  const rowAction = async label => {
    const button = `${targetRow} && Array.from(${targetRow}.querySelectorAll('button')).find(el => !el.disabled && el.textContent.trim() === ${JSON.stringify(label)})`;
    await wait(`!!(${button})`, `Missing ${label} on target account`);
    await js(`(${button}).focus(); (${button}).click()`);
    await wait(`${dialog}?.textContent.includes(${JSON.stringify(target.username)})`, 'The dialog identifies the exact target account');
  };
  await rowAction('停用');
  const beforeCancel = changes.length;
  await click('取消');
  assert.equal(changes.length, beforeCancel, 'Cancel leaves the target unchanged');
  assert.equal(await js('document.activeElement.textContent.trim()'), '停用');
  await rowAction('停用');
  target.generation = 7; // Another independent administration session changed this account.
  readFailure = () => failure(503, 'admin_accounts_unavailable');
  await click('确认停用'); await text('操作结果尚未回读确认');
  assert.equal(changes.at(-1).generation, 1, 'The original edit uses the generation from its confirmation target');
  assert.equal(await js('!!document.querySelector("main table, dialog[open]")'), false,
    'A failed readback cannot leave stale account controls active');
  readFailure = undefined;
  await click('重试'); await text('账号已变更');
  assert.equal(changes.length, beforeCancel + 1, 'Retry only reads; it never repeats a conflicting write');
  await rowAction('停用'); await click('确认停用'); await text('已停用并回读账号');
  assert.deepEqual(changes.at(-1), {method:'PATCH', id:target.id, action:undefined, generation:7});
  assert.ok(await js(`${targetRow}.textContent.includes('已停用')`));
  writeFailure = () => failure(500, 'unexpected');
  await rowAction('启用'); await click('确认启用'); await text('操作结果未确认');
  assert.ok(await js(`${targetRow}.textContent.includes('已停用')`), 'A failed enable is never rendered as enabled');
  writeFailure = undefined;
  await rowAction('启用'); await click('确认启用'); await text('已启用并回读账号');
  assert.equal(changes.at(-1).generation, 8);
  console.log('PASS: target confirmation, generation conflict, failed readback, GET-only retry, disable and enable.');

  writeFailure = () => failure(422, replacementCredential); // Untrusted server detail must never reach the UI.
  await rowAction('重置密码');
  await fill('password', replacementCredential); await click('确认重置密码'); await text('提交格式未通过校验');
  assert.deepEqual(changes.at(-1), {method:'POST', id:target.id, action:'reset-credential', generation:9});
  writeFailure = undefined;
  await rowAction('重置密码');
  assert.ok(await js(`${dialog}.querySelector('input[type="password"]').value === ''`), 'Retry requires re-entering the new credential');
  await fill('password', replacementCredential); await click('确认重置密码'); await text('已重置密码并回读账号');
  assert.equal(changes.at(-1).generation, 9, 'A rejected reset does not advance the generation');

  createFailure = () => failure(409, 'account_conflict');
  await click('新建管理员'); await fill('username', 'new-operator'); await fill('password', initialCredential);
  await click('确认创建'); await text('账号名不可用');
  assert.equal(await js(`${dialog} === null`), true);
  assert.equal(createCount, 2, 'A conflict is never retried automatically');
  assert.ok(!await js(`document.body.innerText.includes(${JSON.stringify(replacementCredential)})`));
  assert.ok(!browserMessages.some(message => message?.includes(replacementCredential)));
  console.log('PASS: credential reset retries explicitly with a new input; unsafe error detail and duplicate account names are not echoed.');

  const confirmBinding = async () => {
    await fill('stable_user_id', stableId);
    await js(`${dialog}.querySelector('input[type=checkbox]').click()`);
    await click('确认绑定钉钉');
  };
  await rowAction('绑定钉钉');
  await fill('stable_user_id', '普通员工显示名');
  assert.equal(await js('document.querySelector("[name=stable_user_id]").validity.patternMismatch'), true);
  await fill('stable_user_id', stableId);
  assert.equal(await js(`${dialog}.querySelector('form').checkValidity()`), false, 'An identity must be independently confirmed');
  writeFailure = () => failure(409, 'account_conflict');
  await confirmBinding(); await text('该 unionId 无法绑定');
  assert.ok(await js(`${targetRow}.textContent.includes('未绑定')`));
  writeFailure = undefined;
  await rowAction('绑定钉钉'); await confirmBinding(); await text('已绑定钉钉并回读账号');
  assert.ok(await js(`${targetRow}.textContent.includes('已绑定')`));
  assert.deepEqual(changes.at(-1), {method:'PUT', id:target.id, action:'dingtalk', generation:10});
  assert.ok(!await js(`(document.body.innerText + location.href + JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).includes(${JSON.stringify(stableId)})`));

  writeFailure = () => failure(503, 'admin_accounts_unavailable');
  await rowAction('解除绑定'); await click('确认解除绑定'); await text('后台账号管理暂不可用');
  assert.equal(await js('!!document.querySelector("main table, dialog[open]")'), false);
  const unavailableWrites = changes.length;
  writeFailure = undefined;
  await click('重试'); await wait(`${targetRow}?.textContent.includes('已绑定')`, 'GET-only retry must show the actual bound status');
  assert.equal(changes.length, unavailableWrites);
  await rowAction('解除绑定'); await click('确认解除绑定'); await text('已解除绑定并回读账号');
  assert.ok(await js(`${targetRow}.textContent.includes('未绑定')`));
  assert.deepEqual(changes.at(-1), {method:'PUT', id:target.id, action:'dingtalk', generation:11});
  console.log('PASS: stable, confirmed DingTalk identity, collision retry, unavailable unbind, then null withdrawal and readback.');

  for (let i = 12; i <= 60; i++) accounts.push(account(`operator-${i}`, i + 1));
  createFailure = undefined;
  const laterName = 'operator-55a';
  readFailure = (page, items) => page === 6 ? json(200, {total:accounts.length,
    items:items.map(row => row.username === laterName ? account(laterName, 999) : row)}) : undefined;
  await click('新建管理员'); await fill('username', laterName); await fill('password', initialCredential);
  await click('确认创建'); await wait(`!${dialog}`, 'The create dialog closes after readback');
  assert.equal(await js(`!!document.querySelector('main table')`), false, 'A matching username with a different UUID cannot confirm creation or expose stale actions');
  await text('操作结果尚未回读确认');
  let failedPageReads = 0;
  readFailure = page => {
    if (page !== 6) return;
    failedPageReads++;
    return failure(503, 'admin_accounts_unavailable');
  };
  await click('重试'); await text('后台账号管理暂不可用');
  assert.equal(failedPageReads, 1, 'A later-page failure waits for an explicit retry');
  await text('操作结果尚未回读确认');
  readFailure = undefined;
  await click('重试'); await text('已创建并回读账号'); await text('第 6 / 7 页');
  assert.ok(await js(`document.querySelector('tbody').innerText.includes(${JSON.stringify(laterName)})`));
  assert.equal(createCount, 3, 'Retry locates the original UUID without another POST');
  await load(); await text(target.username);
  console.log('PASS: missing created UUID keeps actions unavailable until GET-only retry finds the sorted account on page 6.');

  // Exercise the actual Electron launcher without credentials or any connection.
  const cli = spawnSync(process.execPath, ['tests/mvp.cjs', '--origin', 'http://127.0.0.1:0'], {
    cwd:resolve(__dirname, '..'), encoding:'utf8', timeout:5000, killSignal:'SIGKILL',
  });
  assert.equal(cli.status, 1, `Electron must reject an insecure origin and exit: ${cli.error?.code ?? cli.stderr}`);
  assert.match(cli.stderr, /https:/i);
  const {readAccount, disableDisposable, adminApp, accountRow} = require('./mvp.cjs');
  assert.equal(typeof readAccount, 'function', 'Requiring the runner only loads helpers without parsing CLI options');
  console.log('PASS: Electron starts the acceptance CLI directly and importing it leaves the isolated runner active.');
  assert.equal(await js(`!!(${accountRow('operator-0')})`), false, 'A prefix must not select another account for an action');
  assert.equal(await js(`!!(${accountRow(target.username)})`), true);
  assert.equal(await js(adminApp), true, 'Acceptance recognizes the signed-in application');
  const disposable = accounts.find(row => row.username === laterName);
  const snapshot = await readAccount(win, {username:laterName});
  assert.equal(snapshot.id, disposable.id, 'Acceptance finds its account beyond the first 50 rows');
  disposable.generation++; // A write completed but the following UI assertion failed.
  const beforeCleanup = changes.length;
  await assert.rejects(disableDisposable(win, {...snapshot, id:target.id}, csrf), /identity changed/);
  assert.equal(changes.length, beforeCleanup, 'Cleanup never writes to another UUID with the same name');
  await disableDisposable(win, snapshot, csrf);
  assert.equal(disposable.enabled, false);
  assert.deepEqual(changes.at(-1), {method:'PATCH', id:disposable.id, action:undefined, generation:2});
  await disableDisposable(win, snapshot, csrf);
  assert.equal(changes.length, beforeCleanup + 1, 'Cleanup skips an account that is already disabled');
  console.log('PASS: acceptance cleanup finds the account past row 50 and disables it once with its latest generation.');

  const until = async (predicate, description) => {
    for (let i = 0; i < 100; ++i) { if (predicate()) return; await delay(20); }
    assert.fail(description);
  };
  let requestId, canceled = false;
  await cdp.sendCommand('Network.enable');
  cdp.on('message', (_event, method, data) => {
    if (method === 'Network.requestWillBeSent' && data.request.method === 'PATCH' &&
      new URL(data.request.url).pathname === `${accountPath}/${target.id}`) requestId = data.requestId;
    if (method === 'Network.loadingFailed' && data.requestId === requestId && data.canceled) canceled = true;
  });
  let releaseWrite;
  accountWrite = new Promise(resolve => { releaseWrite = resolve; });
  const beforeLeave = changes.length;
  await rowAction('停用'); await click('确认停用');
  await until(() => changes.length === beforeLeave + 1, 'The pending write must reach the server before navigation');
  await js('location.hash = "#/overview"; void 0');
  await text('平台概览');
  await until(() => canceled, 'Leaving settings must cancel its in-flight write in Chromium');
  releaseWrite(failure(401, 'admin_session_required'));
  accountWrite = undefined;
  await js(`location.hash = ${JSON.stringify(settings)}; void 0`);
  await text(target.username);
  assert.ok(await js(`${targetRow}.textContent.includes('已启用')`), 'Reopening settings reads the server, not an abandoned edit');

  writeFailure = () => failure(403, 'admin_forbidden');
  const beforeDeniedWrite = requests.length;
  await rowAction('停用'); await click('确认停用'); await text('无权限访问');
  assert.equal(await js('!!document.querySelector("main table, dialog[open]")'), false);
  assert.ok(!requests.slice(beforeDeniedWrite).includes(`GET ${accountPath}`), 'A denied write never appears as success or rereads restricted data');
  assert.ok(await js('!!document.querySelector("nav")'), 'A 403 is not a session expiry');
  readFailure = () => failure(403, 'admin_forbidden');
  await load(); await text('无权限访问');
  assert.equal(await js('!!document.querySelector("main table")'), false);

  readFailure = undefined;
  writeFailure = () => failure(401, 'admin_session_required');
  await load(); await text(target.username);
  await rowAction('停用'); await click('确认停用'); await text('管理会话已过期');
  await wait('!!document.querySelector("form [name=username]")', 'Current 401 returns to login');
  assert.equal(await js('!!document.querySelector("nav, main table, dialog[open]")'), false);
  assert.equal(await js(adminApp), false, 'Acceptance recognizes the signed-out state');
  const afterExpiry = requests.length;
  await js('location.hash = "#/overview"; void 0');
  await js(`location.hash = ${JSON.stringify(settings)}; void 0`);
  assert.equal(requests.length, afterExpiry, 'History cannot revive protected data after expiry');
  console.log('PASS: unload cancels writes and ignores late 401; active-route 401 clears the session and 403 hides account data without logging out.');
};
