// Run against the built admin UI in a fresh, in-memory Chromium session.
// All API responses and assets are served in process; no backend or external network.
const { app, BrowserWindow, session } = require('electron');
const assert = require('node:assert/strict');
const { readFile, mkdtempSync, rmSync } = require('node:fs');
const { promisify } = require('node:util');
const { join } = require('node:path');
const { tmpdir } = require('node:os');
const profile = mkdtempSync(join(tmpdir(), 'roster-ui-'));
app.setPath('userData', profile);
app.commandLine.appendSwitch('disable-background-networking');
const origin = 'http://admin.test';
const csrf = 'test-' + 'csrf';
const dist = join(__dirname, '../dist');
const json = (status, data) => Response.json(data, { status });
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function run() {
  const isolated = session.fromPartition('roster-test');
  isolated.webRequest.onBeforeRequest((details, cb) => cb({ cancel: new URL(details.url).origin !== origin }));
  let loggedIn = false, employee = null, fault = 0, unavailable = false, secondPage = false;
  let lastPatch, readCount = 0, loginAttempts = 0, holdRead = false, resumeRead;
  let writeFault = 0, malformedWrite = false, logoutFault = false, meFault = false;
  const invalidRequests = [];
  await isolated.protocol.handle('http', async req => {
    const url = new URL(req.url), path = url.pathname;
    if (!path.startsWith('/api/')) {
      if (path !== '/' && !/^\/assets\/[\w.-]+\.(css|js)$/.test(path)) return new Response(null, {status:404});
      const file = path === '/' ? 'index.html' : path.slice(1);
      return new Response(await promisify(readFile)(join(dist, file)), { headers: { 'Content-Type': file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html' } });
    }
    try {
      if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
      if (unavailable) return json(503, { error: {code:'admin_not_configured'} });
      if (path === '/api/admin/auth/login' && req.method === 'POST') {
        loginAttempts++;
        const data = await req.json();
        assert.deepEqual(data, { username: 'fixture', password: loginAttempts === 1 ? 'incorrect' : 'fixture-only' });
        if (loginAttempts === 1) return json(401, {});
        loggedIn = true; return json(200, {csrf_token:csrf});
      }
      if (meFault && path === '/api/admin/auth/me') return json(503, {error:{code:'redis_unavailable'}});
      if (!loggedIn) return json(401, {});
      if (req.method !== 'GET') assert.equal(req.headers.get('X-CSRF-Token'), csrf);
      if (path === '/api/admin/auth/me') return json(200, {csrf_token:csrf});
      if (path === '/api/admin/auth/logout' && req.method === 'POST') { if (logoutFault) return json(503, {}); loggedIn = false; return new Response(null, {status:204}); }
      if (path === '/api/admin/departments') return json(200, {items:[{id:'d1',name:'一部'},{id:'d2',name:'二部'}]});
      if (path === '/api/admin/employees' && req.method === 'GET') {
        readCount++;
        if (holdRead) await new Promise(resolve => { resumeRead = resolve; });
        if (fault) return json(fault, {});
        assert.equal(url.searchParams.get('page_size'), '20');
        const page = url.searchParams.get('page');
        assert.ok(page === '1' || (secondPage && page === '2'));
        return json(200, {items: employee ? [{...employee, name:page === '2' ? '次页员工' : employee.name}] : [], total:secondPage ? 21 : employee ? 1 : 0});
      }
      if (path === '/api/admin/employees' && req.method === 'POST') {
        const body = await req.json();
        assert.deepEqual(body, {stable_user_id:'fixture-id', name:'输入姓名'});
        const exists = !!employee;
        employee ??= {id:'e1', name:'回读姓名', department_id:'d1', department:'一部', status:'active', verification_status:'pending'};
        return json(exists ? 200 : 201, {...employee, name:'非名册回读'});
      }
      if (path === '/api/admin/employees/e1' && req.method === 'PATCH') {
        if (writeFault) return json(writeFault, {});
        if (malformedWrite) return new Response('<html>not the API</html>', {status:200});
        lastPatch = await req.json();
        Object.assign(employee, lastPatch);
        if (lastPatch.department_id === 'd2') employee.department = '二部';
        return json(200, employee);
      }
      throw Error('Unexpected API request: ' + req.method + ' ' + path);
    } catch (e) { invalidRequests.push(e.message); return json(500, {}); }
  });
  const win = new BrowserWindow({show:false, webPreferences:{session:isolated, sandbox:true, backgroundThrottling:false}});
  const js = source => win.webContents.executeJavaScript(source);
  const wait = async (source, description) => {
    for (let i = 0; i < 80; i++) { if (await js(source)) return; await delay(30); }
    throw Error(description + ': ' + invalidRequests.join('; '));
  };
  const text = s => wait(`document.querySelector('main')?.innerText.includes(${JSON.stringify(s)})`, 'Missing UI state: ' + s);
  const click = async s => {
    const target = `Array.from(document.querySelectorAll('button')).find(b => !b.disabled && b.textContent.trim() === ${JSON.stringify(s)})`;
    await wait(target + ' !== undefined', 'Missing action: ' + s); await js(target + '.click()');
  };
  const fill = (name,value) => js(`document.querySelector('[name="${name}"]').value = ${JSON.stringify(value)}`);
  const roster = async () => { await win.loadURL(origin); await click('员工名册'); };
  const add = async () => { await click('新增员工'); await fill('name','输入姓名'); await fill('stable_user_id','fixture-id'); await click('保存员工'); };
  await roster(); await text('管理员登录'); assert.equal(readCount, 0);
  await fill('username','fixture'); await fill('password','incorrect'); await click('登录'); await text('账号或密码');
  holdRead = true;
  await fill('username','fixture'); await fill('password','fixture-only'); await click('登录'); await text('正在加载名册');
  for (let i = 0; !resumeRead && i < 100; i++) await delay(10);
  assert.ok(resumeRead, 'roster request did not start');
  holdRead = false; resumeRead(); await text('暂无员工');
  const rowState = (employment, verification) => wait(`(() => { const cells = [...(document.querySelector('.roster-table tbody tr')?.cells ?? [])].map(c => c.innerText.trim()); return cells.includes(${JSON.stringify(employment)}) && cells.includes(${JSON.stringify(verification)}); })()`, `Missing employee states: ${employment}, ${verification}`);
  await add(); await text('回读姓名'); assert.ok(readCount >= 2); await text('已预登记'); await text('本人扫码');
  await rowState('在职', '待扫码核验');
  await click('改部门'); await fill('department_id','d2'); await click('保存部门'); await text('部门已更新'); assert.deepEqual(lastPatch,{department_id:'d2'});
  await click('停用'); await click('确认停用'); await text('已停用'); assert.deepEqual(lastPatch,{status:'disabled'});
  await rowState('已停用','待扫码核验'); await add(); await text('已存在'); await rowState('已停用','待扫码核验');
  assert.equal(employee.status,'disabled');
  await click('恢复'); await click('确认恢复'); await text('在职'); assert.deepEqual(lastPatch,{status:'active'});
  await rowState('在职','待扫码核验');
  // Only a later server-side verification may change this independent state.
  employee.verification_status = 'verified'; employee.status = 'suspended';
  await click('刷新名册'); await rowState('已挂起','已核验');
  delete employee.verification_status; employee.status = 'active';
  await click('刷新名册'); await rowState('在职','核验状态未知');
  secondPage = true;
  await roster(); await text('回读姓名'); await click('下一页'); await text('次页员工'); await click('上一页'); await text('回读姓名');
  fault = 500; await click('刷新名册'); await text('无法加载'); assert.equal(await js("document.querySelector('main').innerText.includes('回读姓名')"),false);
  fault = 403; await click('重试'); await text('无权限'); assert.equal(await js("!!document.querySelector('.roster-table')"),false);
  fault = 0; await click('重试'); await text('回读姓名');
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  malformedWrite = true; await click('停用'); await click('确认停用'); await text('提交结果未确认'); await text('回读姓名');
  malformedWrite = false; writeFault = 403; await click('停用'); await click('确认停用'); await text('无权限');
  assert.equal(await js("document.body.innerText.includes('回读姓名')"), false); assert.equal(employee.status,'active');
  writeFault = 0; logoutFault = true; await click('退出登录'); await text('退出未确认'); await text('回读姓名');
  logoutFault = false; await click('退出登录'); await text('管理员登录'); assert.equal(loggedIn,false);
  unavailable = true; await roster(); await text('未配置');
  unavailable = false; meFault = true; await roster(); await text('服务暂不可用'); assert.equal(await js("document.body.innerText.includes('未配置')"), false);
  meFault = false; loggedIn = true; fault = 0; await roster(); await text('回读姓名');
  loggedIn = false; await click('刷新名册'); await text('管理员登录'); assert.equal(await js("document.body.innerText.includes('回读姓名')"), false);
  assert.deepEqual(invalidRequests, []);
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  win.destroy(); console.log('PASS: roster browser workflow, pagination, read-back, auth boundaries and error states (mock API).');
}
app.whenReady().then(run).then(() => app.exit(0), error => {console.error(error); app.exit(1);});
process.on('exit', () => rmSync(profile, {recursive:true,force:true}));
