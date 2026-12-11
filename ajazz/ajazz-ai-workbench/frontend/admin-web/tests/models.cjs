const assert = require('node:assert/strict');
const {json} = require('./run.cjs');

const A = 'fixture/employee-chat';
const B = 'fixture/other-chat';
const catalogItems = [
  {id:A, display_name:'隔离测试模型', capabilities:{text:true, image:true, streaming:true}},
  {id:B, display_name:'另一个模型', capabilities:{text:true, image:false, streaming:false}},
];

const csrf = 'models-' + 'csrf';
const employeeId = 'f2f1e9b2-55f0-47cf-bc14-6a235838e60c';
const deptId = '2d51ac0f-0960-474d-a1b8-18247637d886';
const otherDeptId = 'ddc87c87-2a04-449c-80d8-67dead1beda2';
const employeePath = `/api/admin/employees/${employeeId}/model-access`;
const departmentPath = `/api/admin/departments/${deptId}/model-access`;
const employee = {id:employeeId, name:'样例员工', department_id:deptId, department:'测试一部',
  status:'active', verification_status:'verified'};

module.exports = async ({serve, load, click, text, js, wait, requests, origin, win}) => {
  let employeeAccess = {
    employee_id:employeeId, department_id:deptId, revision:2, mode:'default', configured_model_ids:null,
    effective_model_ids:[A], inactive_models:[], enterprise_default_model_ids:[A], department_model_ids:[A, B],
  };
  const employeeWrites = [], departmentWrites = [], groups = [];
  const groupId = '953cb98f-3af3-466d-ab65-f92a65d6465b';
  let conflictSnapshot, readBarrier;
  let catalog = {items:catalogItems, writes_enabled:true};
  let departmentAccess = {department_id:deptId, configured_model_ids:[A, B], effective_model_ids:[A, B], inactive_models:[]};
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    if (path === '/api/admin/auth/me') return json(200, {csrf_token:csrf});
    if (path === '/api/admin/models') return catalog ? json(200, catalog) : json(503, {error:{code:'model_access_unavailable'}});
    if (path === '/api/admin/model-groups' && req.method === 'GET') return json(200, {items:groups});
    if (path === '/api/admin/model-groups' && req.method === 'POST') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      assert.deepEqual(body, {name:'团队对话', model_ids:[A]});
      const group = {id:groupId, ...body};
      groups.push(group);
      return json(201, group);
    }
    if (path === '/api/admin/departments') return json(200, {items:[{id:deptId, name:'测试一部'}, {id:otherDeptId, name:'测试二部'}]});
    if (path === '/api/admin/employees') return json(200, {items:[employee], total:1});
    if (path === departmentPath && req.method === 'GET') return json(200, {...departmentAccess, revision:employeeAccess.revision});
    if (path === `/api/admin/departments/${otherDeptId}/model-access` && req.method === 'GET') {
      return json(200, {department_id:otherDeptId, configured_model_ids:[A], effective_model_ids:[A], inactive_models:[], revision:employeeAccess.revision});
    }
    if (path === departmentPath && req.method === 'PUT') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      departmentWrites.push(body);
      const models = body.model_group_id ? groups.find(group => group.id === body.model_group_id).model_ids : body.model_ids;
      departmentAccess = {...departmentAccess, model_group_id:body.model_group_id ?? null, configured_model_ids:models, effective_model_ids:models};
      const includesB = models.includes(B);
      employeeAccess = {...employeeAccess, revision:employeeAccess.revision + 1, department_model_ids:models,
        effective_model_ids:includesB ? [B] : [], inactive_models:includesB ? [] : [{model_id:B, reason:'not_in_department'}]};
      return json(200, {...departmentAccess, revision:employeeAccess.revision});
    }
    if (path === employeePath && req.method === 'GET') {
      if (readBarrier && await readBarrier === 503) return json(503, {error:{code:'model_access_unavailable'}});
      return json(200, employeeAccess);
    }
    if (path === employeePath && req.method === 'PUT') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      employeeWrites.push(body);
      if (conflictSnapshot) {
        employeeAccess = {...employeeAccess, ...conflictSnapshot};
        conflictSnapshot = undefined;
        return json(409, {error:{code:'model_access_conflict'}});
      }
      const configured = body.mode === 'default' ? null : body.mode === 'group' ?
        groups.find(group => group.id === body.model_group_id).model_ids : body.model_ids;
      employeeAccess = {...employeeAccess, revision:employeeAccess.revision + 1, mode:body.mode,
        model_group_id:body.model_group_id ?? null, configured_model_ids:configured, effective_model_ids:configured ?? [A], inactive_models:[]};
      return json(200, employeeAccess);
    }
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  await load();
  await click('模型管理');
  await text('员工列表');
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[aria-label="模型管理视图"] button'), el => el.textContent)`),
    ['员工分配', '部门分配', '模型组', '模型目录']);
  await click('模型目录');
  await text(A);
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[aria-label="模型目录表格"] tbody th code'), el => el.textContent)`), [A, B]);

  // The roster detail owns this link. Exercise its canonical destination directly.
  await js(`location.hash = '#/models?employeeId=${employeeId}'; void 0`);
  await text('使用企业默认');
  const ids = title => js(`Array.from(document.querySelectorAll(${JSON.stringify(`[aria-label="${title}"] code`)}), el => el.textContent)`);
  assert.deepEqual(await ids('实际生效模型'), [A], 'An employee inherits the enterprise default within the department ceiling');
  assert.deepEqual(await ids('当前部门上限'), [A, B]);
  assert.deepEqual(await ids('已保存配置'), []);

  const setMode = mode => js(`document.querySelector('input[name="accessMode"][value="${mode}"]').click()`);
  const toggle = id => js(`Array.from(document.querySelectorAll('input[name="modelId"]')).find(input => input.value === ${JSON.stringify(id)}).click()`);
  await setMode('custom');
  await toggle(B);
  const beforeSave = requests.length;
  await click('保存员工授权');
  await text('已保存并回读服务器授权');
  assert.deepEqual(employeeWrites, [{expected_revision:2, expected_department_id:deptId, mode:'custom', model_ids:[B]}]);
  const writeIndex = requests.indexOf(`PUT ${employeePath}`, beforeSave);
  assert.ok(writeIndex >= beforeSave && requests.indexOf(`GET ${employeePath}`, writeIndex + 1) > writeIndex,
    'A successful write must reread the employee from the server');
  assert.deepEqual(await ids('已保存配置'), [B]);
  assert.deepEqual(await ids('实际生效模型'), [B], 'A personal selection replaces the enterprise default');
  console.log('PASS: catalog capabilities, roster deep link, inheritance, custom employee write and GET readback.');

  await toggle(B);
  await click('保存员工授权');
  await wait(`Array.from(document.querySelectorAll('.model-access-meta dd')).some(el => el.textContent === '个人无模型')`,
    'Server readback must distinguish an explicitly empty override from inheritance');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:3, expected_department_id:deptId, mode:'custom', model_ids:[]});
  assert.deepEqual(await ids('已保存配置'), []);
  assert.deepEqual(await ids('实际生效模型'), []);

  await setMode('default');
  await click('保存员工授权');
  await text('继承企业默认模型授权');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:4, expected_department_id:deptId, mode:'default'});
  assert.deepEqual(await ids('实际生效模型'), [A]);
  console.log('PASS: an explicit empty employee override and restored inheritance round-trip separately.');

  const select = async (name, value) => {
    const element = `document.querySelector('select[name="${name}"]')`;
    await wait(`Array.from(${element}?.options ?? []).some(option => option.value === ${JSON.stringify(value)})`,
      `Missing ${name} option ${value}`);
    await js(`${element}.value = ${JSON.stringify(value)}; ${element}.dispatchEvent(new Event('change', {bubbles:true}));`);
  };
  const closeDialog = async () => {
    if (await js('!!document.querySelector("dialog[open]")')) await click('关闭');
  };
  const openDepartment = async () => {
    await closeDialog(); await click('部门分配');
    const button = `document.querySelector('[data-department-id="${deptId}"] button')`;
    await wait(`!!${button}`, 'Department row is visible'); await js(`${button}.click()`); await text('部门授权详情');
  };
  const openEmployee = async () => {
    await closeDialog(); await click('员工分配');
    const button = `document.querySelector('[data-employee-id="${employeeId}"] button')`;
    await wait(`!!${button}`, 'Employee row is visible'); await js(`${button}.click()`); await text('员工授权详情');
  };
  await setMode('custom'); await toggle(B); await click('保存员工授权'); await text('已保存并回读服务器授权');
  await openDepartment();
  assert.deepEqual(await ids('已保存配置'), [A, B]);
  await toggle(B); await click('保存部门授权'); await text('已保存并回读服务器授权');
  assert.deepEqual(departmentWrites.at(-1), {expected_revision:6, model_ids:[A]});
  assert.deepEqual(await ids('实际生效模型'), [A]);
  await openEmployee();
  await text('超出当前部门上限');
  assert.deepEqual(await ids('未生效模型'), [B]);
  assert.deepEqual(await ids('已保存配置'), [B], 'The configured override survives department withdrawal');
  assert.deepEqual(await ids('实际生效模型'), []);
  await openDepartment();
  await toggle(B); await click('保存部门授权'); await text('已保存并回读服务器授权');
  assert.deepEqual(departmentWrites.at(-1), {expected_revision:7, model_ids:[A, B]});
  await openEmployee();
  assert.deepEqual(await ids('已保存配置'), [B]);
  assert.deepEqual(await ids('实际生效模型'), [B], 'Restoring the department ceiling reactivates the saved employee choice');
  assert.deepEqual(await ids('未生效模型'), []);
  console.log('PASS: department write/readback, retained inactive employee choice and reactivation.');

  const employeeForm = `document.querySelector('form[aria-label="编辑员工授权"]')`;
  const checkedIds = () => js(`Array.from(document.querySelectorAll('input[name="modelId"]:checked'), input => input.value)`);
  const employeeSaveDisabled = () => js(`${employeeForm}.querySelector('button[type="submit"]').disabled`);
  conflictSnapshot = {revision:9, configured_model_ids:[A], effective_model_ids:[A]};
  let releaseRead;
  readBarrier = new Promise(resolve => { releaseRead = resolve; });
  const writesBeforeConflict = employeeWrites.length;
  await toggle(A); await click('保存员工授权');
  await text('正在确认服务器上的授权');
  assert.equal(await js(`!!${employeeForm}`), false, 'A stale editor is unavailable while reading the current revision');
  releaseRead(503);
  await text('回读尚未确认');
  readBarrier = undefined;
  assert.equal(await js(`!!${employeeForm}`), false, 'A failed readback cannot reopen the stale editor');
  await click('重试'); await text('已回读服务器，请重新选择');
  assert.equal(employeeWrites.length, writesBeforeConflict + 1, 'A 409 must not trigger an automatic PUT');
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.deepEqual(await checkedIds(), [A], 'The stale draft is discarded in favor of the server selection');
  assert.equal(await employeeSaveDisabled(), true);
  await toggle(B); await click('保存员工授权'); await text('已保存并回读服务器授权');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:9, expected_department_id:deptId, mode:'custom', model_ids:[A, B]});
  console.log('PASS: a stale revision blocks writes during GET readback and requires deliberate reselection.');

  conflictSnapshot = {department_id:otherDeptId, department_model_ids:[A], effective_model_ids:[A],
    inactive_models:[{model_id:B, reason:'not_in_department'}]};
  await toggle(A); await click('保存员工授权'); await text('已回读服务器，请重新选择');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:10, expected_department_id:deptId, mode:'custom', model_ids:[B]});
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('.model-access-meta dd code'), el => el.textContent)`), [employeeId, otherDeptId]);
  assert.deepEqual(await checkedIds(), [A, B]);
  assert.equal(await employeeSaveDisabled(), true);
  await toggle(B); await click('保存员工授权'); await text('已保存并回读服务器授权');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:10, expected_department_id:otherDeptId, mode:'custom', model_ids:[A]});
  console.log('PASS: a transfer at the same revision requires the department from fresh GET before resubmitting.');

  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
  assert.equal(await js('innerWidth'), 360);
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'),
    'Employee editor keeps the page within a phone-width viewport');
  assert.ok(await js(`(() => {
    const search = document.querySelector('input[name="employeeSearch"]');
    const {left, right, height} = search.getBoundingClientRect();
    return search.labels.length === 1 && left >= 16 && right <= innerWidth - 16 && height >= 32;
  })()`), 'The employee search fits a narrow viewport');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  console.log('PASS: employee search and model editor fit a narrow viewport.');

  await closeDialog();
  await click('新建模型组');
  await js(`document.querySelector('[name="groupName"]').value = '团队对话';
    document.querySelector('[name="groupModelId"]').click();`);
  await click('保存模型组');
  await wait(`document.querySelector('[aria-label="模型分组表格"]')?.textContent.includes('团队对话')`, 'Group appears after readback');
  await openDepartment();
  await setMode('group'); await select('modelGroupId', groupId); await click('保存部门授权');
  await text('已保存并回读服务器授权');
  assert.equal(departmentWrites.at(-1).model_group_id, groupId);
  await openEmployee();
  await setMode('group'); await select('modelGroupId', groupId); await click('保存员工授权');
  await text('已保存并回读服务器授权');
  assert.equal(employeeWrites.at(-1).model_group_id, groupId);
  assert.equal(employeeWrites.at(-1).mode, 'group');
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.ok(await js(`document.querySelector('.model-access-meta').textContent.includes('团队对话')`));
  console.log('PASS: create a model group and assign it to a department and an employee with readback.');

  const reopenPage = async () => { await closeDialog(); await click('平台概览'); await click('模型管理'); await click('模型目录'); };
  catalog = {items:catalogItems, writes_enabled:false};
  await reopenPage();
  await text('模型授权当前为只读');
  await openEmployee();
  await text('模型授权当前为只读');
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.equal(await js(`!!${employeeForm}`), false, 'Write controls are absent when catalog writes are disabled');

  catalog = null;
  await reopenPage(); await text('模型目录暂不可用');
  assert.equal(await js(`document.querySelector('main').innerText.includes('目录中没有可分配的模型')`), false);
  await openEmployee(); await text('模型目录暂不可用');
  assert.deepEqual(await ids('已保存配置'), [A]);
  assert.equal(await js(`!!${employeeForm}`), false, 'Missing catalog disables editing even when access can be read');

  catalog = {items:[], writes_enabled:true};
  await reopenPage(); await text('目录中没有可分配的模型');
  assert.equal(await js(`document.querySelector('main').innerText.includes('模型目录暂不可用')`), false);
  console.log('PASS: writes disabled, catalog unavailable, and confirmed empty catalog are distinct.');
};
