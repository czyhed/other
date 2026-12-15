const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');
const csrf = 'test-' + 'csrf';

module.exports = async ({win, serve, origin, js, wait, text, click, fill, load}) => {
  let loggedIn = false, employee = null, fault = 0, unavailable = false, secondPage = false;
  const departments = [{id:'d1', name:'一部'}, {id:'d2', name:'二部'}];
  let lastPatch, readCount = 0, loginAttempts = 0, holdRead = false, resumeRead;
  let searchRows, expireSecondBatch = false;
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
      if (path === '/api/admin/departments') return json(200, {items:departments});
      if (path === '/api/admin/employees' && req.method === 'GET') {
        readCount++;
        if (holdRead) await new Promise(resolve => { resumeRead = resolve; });
        if (fault) return json(fault, {});
        if (searchRows) {
          const page = Number(url.searchParams.get('page')), size = Number(url.searchParams.get('page_size'));
          assert.ok(page >= 1 && size > 0 && size <= 100);
          if (expireSecondBatch && page === 2) { loggedIn = false; return json(401, {}); }
          return json(200, {items:searchRows.slice((page - 1) * size, page * size), total:searchRows.length});
        }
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
        if (writeFault) return json(writeFault, writeFault === 404 ? {error:{code:'not_found'}} : {});
        if (malformedWrite) return new Response('<html>not the API</html>', {status:200});
        lastPatch = await req.json();
        const department = departments.find(d => d.id === lastPatch.department_id);
        if (lastPatch.department_id && !department) return json(404, {error:{code:'not_found'}});
        Object.assign(employee, lastPatch);
        if (department) employee.department = department.name;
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
  const checkTarget = async (action, id) => {
    await click(action);
    const heading = await js(`document.querySelector('.roster-form h3').innerText`);
    assert.ok(heading.includes('回读姓名') && heading.includes(id), `${action} must identify employee ${id}, got ${heading}`);
    await click('取消');
  };
  await checkTarget('恢复', 'e2+/42');
  await checkTarget('改部门', 'e2+/42');
  await click('上一页'); await rowState('在职','核验状态未知');
  await checkTarget('停用', 'e1');
  console.log('PASS: employee details and scoped links distinguish same-name employees across pages and fit a narrow viewport.');
  fault = 500; await click('刷新名册'); await text('无法加载'); assert.equal(await js("document.querySelector('main').innerText.includes('回读姓名')"),false);
  fault = 403; await click('重试'); await text('无权限'); assert.equal(await js("!!document.querySelector('.roster-table')"),false);
  fault = 0; await click('重试'); await text('回读姓名');
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  writeFault = 409; await click('改部门'); await fill('department_id','d1'); await click('保存部门'); await text('未能保存');
  assert.equal(await js("document.querySelector('.roster-table tbody tr').cells[1].innerText.trim()"), '二部');
  assert.equal(employee.department_id, 'd2');
  await click('取消');
  writeFault = 404;
  const beforeMissing = readCount;
  await click('改部门'); await fill('department_id','d1'); await click('保存部门');
  await wait(`!!document.querySelector('.roster-feedback')`, 'Missing roster write result');
  assert.match(await js(`document.querySelector('.roster-feedback').innerText`), /员工或部门.*不可用/);
  await rowState('在职','核验状态未知');
  assert.ok(readCount > beforeMissing, 'Missing target must refresh the roster');
  assert.equal(await js(`document.querySelector('.roster-table tbody tr').cells[1].innerText.trim()`), '二部');
  writeFault = 0;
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
  departments.push({id:' d2+/42 ', name:'二部'});
  await click('刷新名册'); await click('改部门');
  const options = await js(`Array.from(document.querySelector('[name=department_id]').options, o => [o.value, o.label])`);
  assert.deepEqual(options[0], ['d1','一部']);
  assert.match(options[1][1], /二部.*d2/);
  assert.match(options[2][1], /二部.*d2\+\/42/);
  assert.notEqual(options[1][1], options[2][1]);
  await fill('department_id',' d2+/42 '); await click('保存部门');
  await wait(`!!document.querySelector('.roster-feedback')`, 'Missing department change result');
  assert.deepEqual(lastPatch, {department_id:' d2+/42 '});
  await text('部门已更新');
  await click('查看详情');
  assert.equal((await detailValues()).所属部门, options[2][1]);
  assert.equal(await js(`document.querySelector('.roster-table tbody tr').cells[1].innerText.trim()`), options[2][1]);
  await click('关闭详情');
  console.log('PASS: same-name roster departments retain distinct IDs in choices, PATCH, list and details.');
  // The 21st combined match is beyond the first 100-row API batch. Both departments are named 二部.
  employee.name = '同名员工20';
  searchRows = [
    ...Array.from({length:79}, (_, i) => ({...employee, id:`other-${i}`, name:`其他员工${i}`})),
    {...employee, id:'another', name:'同名员工', department_id:'d2'},
    ...Array.from({length:20}, (_, i) => ({...employee, id:`staff-${i}`, name:`同名员工${i}`})),
    employee,
  ];
  await click('刷新名册'); await text('其他员工0');
  await click('下一页'); await text('其他员工20');
  const search = `document.querySelector('.roster-card form[role="search"]')`;
  assert.ok(await js(`!!${search}`), 'The roster needs an employee and department search form');
  cdp.attach('1.3');
  try {
    await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
    assert.deepEqual(await js(`Array.from(${search}.querySelectorAll('input, select, button'), el => {
      const {left, right, height} = el.getBoundingClientRect();
      return left >= 0 && right <= innerWidth && height > 0;
    })`), [true,true,true,true], 'Both fields and actions must fit the narrow viewport');
  } finally {
    cdp.detach();
  }
  await fill('employeeSearch',' 同名 '); await fill('departmentId',' d2+/42 ');
  await click('搜索'); await text('第 1 / 2 页');
  const names = () => js(`Array.from(document.querySelectorAll('.roster-table tbody tr'), row => row.cells[0].innerText)`);
  assert.deepEqual(await names(), Array.from({length:20}, (_, i) => `同名员工${i}`));
  await click('下一页'); await text('第 2 / 2 页');
  assert.deepEqual(await names(), ['同名员工20']);
  employee.name = '同名员工更新';
  await click('刷新名册'); await text('同名员工更新');
  assert.deepEqual(await names(), ['同名员工更新']);
  await click('改部门');
  assert.equal(await js(`${search}.querySelector('button[type="submit"]').disabled`), true);
  await fill('department_id','d2'); await click('保存部门'); await text('已匹配 20 人');
  assert.deepEqual(await names(), Array.from({length:20}, (_, i) => `同名员工${i}`), 'Moving the last match must return to the remaining page');
  await fill('employeeSearch','E1'); await click('搜索'); await text('没有匹配的员工');
  await fill('departmentId',''); await click('搜索'); await text('已匹配 1 人');
  assert.deepEqual(await names(), ['同名员工更新']);
  await click('重置'); await text('其他员工0'); await text('第 1 / 6 页');
  assert.deepEqual(await js(`Array.from(${search}.querySelectorAll('input, select'), el => el.value)`), ['', '']);
  expireSecondBatch = true;
  await fill('departmentId','d2'); await click('搜索'); await loginForm(); await text('管理会话已过期');
  assert.equal(await js(`!!document.querySelector('.roster-card')`), false);
  console.log('PASS: combined roster search uses department IDs across API pages, paginates, reloads after edits, resets and expires on a later 401.');
  searchRows = undefined; loggedIn = true; employee.name = '回读姓名';
  await roster(); await text('回读姓名');
  loggedIn = false; await click('刷新名册'); await loginForm(); await text('管理会话已过期');
  assert.equal(await js("document.body.innerText.includes('回读姓名')"), false);
  assert.deepEqual(await js('[localStorage.length, sessionStorage.length]'), [0,0]);
  console.log('PASS: roster browser workflow, pagination, read-back, auth boundaries, retry and error states (mock API).');
};
