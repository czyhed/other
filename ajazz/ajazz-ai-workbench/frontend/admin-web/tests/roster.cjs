const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');
const csrf = 'test-' + 'csrf';

module.exports = async ({win, serve, origin, js, wait, text, click, fill, load}) => {
  let loggedIn = false, employee = null, fault = 0, unavailable = false, secondPage = false;
  let lastPatch, readCount = 0, loginAttempts = 0, holdRead = false, resumeRead;
  let writeFault = 0, malformedWrite = false, logoutFault = false, meFault = false;
  serve(async req => {
    const url = new URL(req.url), path = url.pathname;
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
      if (req.method !== 'GET') {
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('X-CSRF-Token'), csrf);
    }
      if (path === '/api/admin/auth/me') return json(200, {csrf_token:csrf});
      if (path === '/api/admin/auth/logout' && req.method === 'POST') {
      if (logoutFault === 503) return json(503, {});
      if (logoutFault === 200) return new Response('<html>not the API</html>');
      loggedIn = false;
      return new Response(null, {status:204});
    }
      if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
      if (path === '/api/admin/departments') return json(200, {items:[{id:'d1',name:'一部'},{id:'d2',name:'二部'}]});
      if (path === '/api/admin/employees' && req.method === 'GET') {
        readCount++;
        if (holdRead) await new Promise(resolve => { resumeRead = resolve; });
        if (fault) return json(fault, {});
        assert.equal(url.searchParams.get('page_size'), '20');
        const page = url.searchParams.get('page');
        assert.ok(page === '1' || (secondPage && page === '2'));
        const row = page === '2' ? {
          id:'e2+/42', name:employee.name, department_id:'d1', department:'一部', status:'disabled', verification_status:'verified',
        } : employee;
        return json(200, {items:row ? [row] : [], total:secondPage ? 21 : employee ? 1 : 0});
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
  });
  const roster = async () => { await load(); await click('权限管理'); };
  const loginForm = () => wait('!!document.querySelector("form [name=username]")', 'Missing administrator login form');
  const add = async () => { await click('新增员工'); await fill('name','输入姓名'); await fill('stable_user_id','fixture-id'); await click('保存员工'); };
  await load(); await loginForm(); assert.equal(readCount, 0);
  await fill('username','fixture'); await fill('password','incorrect'); await click('进入工作台'); await text('账号或密码');
  holdRead = true;
  await fill('username','fixture'); await fill('password','fixture-only'); await click('进入工作台');
  await text('平台概览'); await click('权限管理'); await text('正在加载名册');
  for (let i = 0; !resumeRead && i < 100; i++) await delay(10);
  assert.ok(resumeRead, 'roster request did not start');
  holdRead = false; resumeRead(); await text('暂无员工');
  const rowState = (employment, verification) => wait(`(() => { const cells = [...(document.querySelector('.roster-table tbody tr')?.cells ?? [])].map(c => c.innerText.trim()); return cells.includes(${JSON.stringify(employment)}) && cells.includes(${JSON.stringify(verification)}); })()`, `Missing employee states: ${employment}, ${verification}`);
  await add(); await text('回读姓名'); assert.ok(readCount >= 2); await text('已预登记'); await text('本人扫码');
  await rowState('在职', '待扫码核验');
  await click('查看详情');
  await wait(`!!document.querySelector('dialog[open][aria-labelledby="roster-details-title"]')`, 'Employee details must open as a named dialog');
  const detailValues = () => js(`Object.fromEntries([...document.querySelectorAll('dialog[open] dt')].map(term => [term.textContent, term.nextElementSibling.textContent]))`);
  assert.deepEqual(await detailValues(), {
    员工姓名:'回读姓名', 员工ID:'e1', 所属部门:'一部', 在职状态:'在职', 身份核验:'待扫码核验',
  });
  await click('关闭详情');
  await wait(`!document.querySelector('dialog[open]')`, 'Employee details must close');
  await click('改部门'); await fill('department_id','d2'); await click('保存部门'); await text('部门已更新');
  await wait(`document.querySelector('.roster-table tbody tr')?.cells[1]?.innerText.trim() === '二部'`, 'Updated department must appear in the roster read-back');
  assert.deepEqual(lastPatch,{department_id:'d2'});
  await click('停用'); await click('确认停用'); await text('已停用'); assert.deepEqual(lastPatch,{status:'disabled'});
  await rowState('已停用','待扫码核验'); await add(); await text('已存在'); await rowState('已停用','待扫码核验');
  assert.equal(employee.status,'disabled');
  await click('恢复'); await click('确认恢复'); await rowState('在职','待扫码核验');
  assert.deepEqual(lastPatch,{status:'active'});
  // Only a later server-side verification may change this independent state.
  employee.verification_status = 'verified'; employee.status = 'suspended';
  await click('刷新名册'); await rowState('已挂起','已核验');
  delete employee.verification_status; employee.status = 'active';
  await click('刷新名册'); await rowState('在职','核验状态未知');
  secondPage = true;
  await roster(); await rowState('在职','核验状态未知');
  await click('下一页'); await rowState('已停用','已核验');
  await click('查看详情');
  await wait(`!!document.querySelector('dialog[open]')`, 'Second-page employee details must open');
  assert.deepEqual(await detailValues(), {
    员工姓名:'回读姓名', 员工ID:'e2+/42', 所属部门:'一部', 在职状态:'已停用', 身份核验:'已核验',
  });
  assert.deepEqual(await js(`Object.fromEntries([...document.querySelectorAll('dialog[open] a[href]')].map(link => [link.textContent.trim(), link.getAttribute('href')]))`), {
    查看用量:'#/overview/usage?employeeId=e2%2B%2F42',
    查看调用日志:'#/overview/calls?employeeId=e2%2B%2F42',
    模型管理:'#/models?employeeId=e2%2B%2F42',
  }, 'All employee links must carry only the selected employee ID, even when names match across pages');
  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  try {
    await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
    assert.deepEqual(await js(`(() => {
      const dialog = document.querySelector('dialog[open]');
      const frame = dialog.getBoundingClientRect();
      return {
        viewport: innerWidth,
        fits: frame.left >= 0 && frame.right <= innerWidth && dialog.scrollWidth <= dialog.clientWidth,
        focused: dialog.contains(document.activeElement),
      };
    })()`), {viewport:360, fits:true, focused:true}, 'The details and links must fit the narrow viewport and receive focus');
    await cdp.sendCommand('Emulation.setFocusEmulationEnabled', {enabled:true});
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await wait(`!document.querySelector('dialog')`, 'Escape must dismiss employee details');
  } finally {
    cdp.detach();
  }
  await click('上一页'); await rowState('在职','核验状态未知');
  console.log('PASS: employee details and scoped links distinguish same-name employees across pages and fit a narrow viewport.');
  fault = 500; await click('刷新名册'); await text('无法加载'); assert.equal(await js("document.querySelector('main').innerText.includes('回读姓名')"),false);
  fault = 403; await click('重试'); await text('无权限'); assert.equal(await js("!!document.querySelector('.roster-table')"),false);
  fault = 0; await click('重试'); await text('回读姓名');
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  writeFault = 409; await click('改部门'); await fill('department_id','d1'); await click('保存部门'); await text('未能保存');
  assert.equal(await js("document.querySelector('.roster-table tbody tr').cells[1].innerText.trim()"), '二部');
  assert.equal(employee.department_id, 'd2');
  await click('取消'); writeFault = 0;
  malformedWrite = true; await click('停用'); await click('确认停用'); await text('提交结果未确认'); await text('回读姓名');
  malformedWrite = false; writeFault = 403; await click('停用'); await click('确认停用'); await text('无权限');
  assert.equal(await js("document.body.innerText.includes('回读姓名')"), false); assert.equal(employee.status,'active');
  writeFault = 0;
  for (const status of [503, 200]) {
    logoutFault = status; await click('退出登录'); await text('退出未确认'); await text('回读姓名');
  }
  logoutFault = 0; await click('退出登录'); await loginForm(); assert.equal(loggedIn,false);
  unavailable = true; await load(); await text('未配置');
  unavailable = false; meFault = true; await click('重试'); await text('服务暂不可用'); assert.equal(await js("document.body.innerText.includes('未配置')"), false);
  assert.equal(await js('!!document.querySelector("nav")'), false);
  meFault = false; loggedIn = true; fault = 0; await click('重试'); await text('平台概览'); await click('权限管理'); await text('回读姓名');
  loggedIn = false; await click('刷新名册'); await loginForm(); await text('管理会话已过期');
  assert.equal(await js("document.body.innerText.includes('回读姓名')"), false);
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  console.log('PASS: roster browser workflow, pagination, read-back, auth boundaries, retry and error states (mock API).');
};
