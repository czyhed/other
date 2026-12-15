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
  let conflictSnapshot, readBarrier, writeBarrier;
  const firstLoginPath = '/api/admin/model-groups/first-login-default';
  let firstLoginDefault = {revision:0, model_group_id:null};
  const firstLoginWrites = [];
  let defaultFailure, defaultReadBarrier, defaultReadOverride, groupFailure;
  let catalog = {items:catalogItems, writes_enabled:true};
  let departmentAccess = {department_id:deptId, configured_model_ids:[A, B], effective_model_ids:[A, B], inactive_models:[]};
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    if (path === '/api/admin/auth/me') return json(200, {csrf_token:csrf});
    if (path === '/api/admin/models') return catalog ? json(200, catalog) : json(503, {error:{code:'model_access_unavailable'}});
    if (path === '/api/admin/model-groups' && req.method === 'GET') return json(200, {items:groups});
    if (path === firstLoginPath && req.method === 'GET') {
      if (defaultReadBarrier) await defaultReadBarrier;
      return defaultReadOverride ? defaultReadOverride() : json(200, firstLoginDefault);
    }
    if (path === firstLoginPath && req.method === 'PUT') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      firstLoginWrites.push(body);
      assert.equal(body.expected_revision, firstLoginDefault.revision);
      if (defaultFailure) {
        if (defaultFailure.status === 409) firstLoginDefault = {...firstLoginDefault, revision:firstLoginDefault.revision + 1};
        return json(defaultFailure.status, {error:{code:defaultFailure.code}});
      }
      firstLoginDefault = {revision:firstLoginDefault.revision + 1, ...(body.model_ids ?
        {model_group_id:'default-snapshot', model_ids:body.model_ids} : {model_group_id:body.model_group_id})};
      return json(200, firstLoginDefault);
    }
    if (path === '/api/admin/model-groups' && req.method === 'POST') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      assert.deepEqual(body, {name:'团队对话', model_ids:[A]});
      if (groupFailure) return json(409, {error:{code:groupFailure}});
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
      if (writeBarrier) await writeBarrier;
      if (conflictSnapshot) {
        employeeAccess = {...employeeAccess, ...conflictSnapshot};
        conflictSnapshot = undefined;
        return json(409, {error:{code:'model_access_conflict'}});
      }
      const configured = body.mode === 'default' ? null : body.mode === 'group' ?
        groups.find(group => group.id === body.model_group_id).model_ids : body.model_ids;
      if (employeeAccess.requires_explicit_restore) employeeAccess.requires_explicit_restore = false;
      if (body.mode === 'custom' && employeeAccess.custom_department_model_ids) {
        employeeAccess.department_model_ids = employeeAccess.custom_department_model_ids;
      }
      employeeAccess = {...employeeAccess, revision:employeeAccess.revision + 1, mode:body.mode,
        model_group_id:body.model_group_id ?? null, configured_model_ids:configured, effective_model_ids:configured ?? [A], inactive_models:[]};
      return json(200, employeeAccess);
    }
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  await load();
  await click('权限管理');
  const rosterName = `document.querySelector('.roster-table tbody td')`;
  await wait(`${rosterName}?.textContent === ${JSON.stringify(employee.name)}`, 'Roster employee name is visible');
  const rosterWeight = await js(`getComputedStyle(${rosterName}).fontWeight`);
  await click('模型管理');
  await text('员工列表');
  const employeeRow = `document.querySelector('[data-employee-id="${employeeId}"]')`;
  const modelName = `${employeeRow}?.querySelector('th[scope="row"]')`;
  await wait(`!!${modelName}`, 'Model employee name is a row header');
  assert.equal(await js(`getComputedStyle(${modelName}).fontWeight`), rosterWeight,
    'Model employee names use the same weight as roster names');
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[aria-label="模型管理视图"] button'), el => el.textContent)`),
    ['员工分配', '部门分配', '模型组', '模型目录']);

  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  const assignmentButton = `${employeeRow}.querySelector('button')`;
  const normalDepartmentModels = employeeAccess.department_model_ids;
  employeeAccess.department_model_ids = [A, B, ...Array.from({length:40}, (_, i) => `fixture/model-${i}`)];
  try {
    for (const [width, height] of [[1280, 800], [375, 375]]) {
      await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor:1, mobile:false});
      await js(`${assignmentButton}.focus(); ${assignmentButton}.click()`);
      await wait(`document.querySelector('[aria-label="当前部门上限"] li:last-child')?.innerText === 'fixture/model-39'`,
        'Tall assignment content is visible');
      const positions = `(() => {
        const dialog = document.querySelector('dialog[open]');
        const heading = document.getElementById(dialog.getAttribute('aria-labelledby'));
        const close = heading.parentElement.querySelector('button');
        const save = dialog.querySelector('button[type="submit"]');
        const bounds = element => {
          const {top, right, bottom, left} = element.getBoundingClientRect();
          return {top, right, bottom, left};
        };
        return {heading:bounds(heading), close:bounds(close), save:bounds(save)};
      })()`;
      const before = await js(positions);
      await js(`document.querySelector('dialog[open] button[type="submit"]').scrollIntoView({block:'end'})`);
      const after = await js(positions);
      assert.ok(before.save.bottom > height && after.save.bottom <= height && after.save.top >= after.close.bottom,
        `Assignment content scrolls to the save button at ${width}×${height}`);
      for (const control of ['heading', 'close']) {
        assert.deepEqual(after[control], before[control], `${control} stays pinned at ${width}×${height}`);
        const {top, right, bottom, left} = after[control];
        assert.ok(top >= 0 && left >= 0 && bottom <= height && right <= width,
          `${control} stays in view at ${width}×${height}`);
      }
      await click('关闭');
      await wait(`!document.querySelector('dialog[open]') && document.activeElement === ${assignmentButton}`,
        'Closing after scrolling restores focus to the employee row');
    }
  } finally {
    employeeAccess.department_model_ids = normalDepartmentModels;
    await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  }
  console.log('PASS: roster weight matches model names, and the assignment header stays visible while the body scrolls.');

  const catalogNames = () => js(`Array.from(document.querySelectorAll('[aria-label="模型目录表格"] tbody th'), el => el.textContent)`);
  const filterCatalog = value => js(`(() => {
    const input = document.querySelector('[aria-label="筛选模型"] input[type=search]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, ${JSON.stringify(value)});
    input.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  const flash = 'fixture/deepseek-v4.1-flash';
  const sol = 'fixture/gpt-6.1-sol';
  const images = ['gpt-image-2.6-sunburst', 'gpt-image-2.6-flare', 'gemini-nano-banana-3'];
  const namedItems = [
    {...catalogItems[0], id:sol},
    ...images.map(name => ({id:`fixture/${name}`, display_name:'图片生成模型', capabilities:{text:false, image:true, streaming:false}})),
  ];
  catalog = {items:namedItems, writes_enabled:true};
  await click('模型目录');
  await wait(`document.querySelector('[aria-label="模型目录表格"] tbody th') !== null`, 'Catalog loads');
  assert.deepEqual(await catalogNames(), ['gpt-6.1-sol', 'gpt-image-2.6-sunburst-生图', 'gpt-image-2.6-flare-生图', 'gemini-nano-banana-3-生图'],
    'Catalog names distinguish image generation from a vision-capable chat model and drop stale models');
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[aria-label="模型目录表格"] thead th'), el => el.textContent)`), ['模型名称']);
  await filterCatalog('生图');
  assert.equal((await catalogNames()).length, 3, 'Image generation models are searchable by their displayed suffix');
  await filterCatalog('gpt-6.1-sol');
  assert.deepEqual(await catalogNames(), ['gpt-6.1-sol']);
  await filterCatalog(sol);
  assert.deepEqual(await catalogNames(), ['gpt-6.1-sol'], 'The originating ID remains searchable');
  await click('模型组');
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]').length === 4`, 'Default group uses the current catalog');
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[name="firstLoginModelId"]'), input => input.closest('label').querySelector('span').textContent)`),
    ['gpt-6.1-sol', 'gpt-image-2.6-sunburst-生图', 'gpt-image-2.6-flare-生图', 'gemini-nano-banana-3-生图']);
  assert.equal(firstLoginWrites.length, 0, 'Opening the catalog and default editor never chooses models for the administrator');
  await js(`document.querySelector('[name="firstLoginModelId"][value="${sol}"]').click()`);
  await js(`(() => {
    const input = document.querySelector('[aria-label="搜索默认组模型"]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '生图');
    input.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]').length === 3`, 'Default choices support image-label search');
  await js(`document.querySelector('[name="firstLoginModelId"][value="fixture/gpt-image-2.6-sunburst"]').click()`);
  await click('保存首次登录默认模型组');
  await text('已保存并回读首次登录默认模型组');
  assert.deepEqual(firstLoginWrites, [{expected_revision:0, model_ids:[sol, 'fixture/gpt-image-2.6-sunburst']}],
    'Display labels and filtering must preserve full model IDs and previously selected models in the saved group');
  firstLoginDefault = {revision:0, model_group_id:null};
  firstLoginWrites.length = 0;
  await click('模型目录');
  await text('gpt-6.1-sol');
  const beforeRefresh = requests.length;
  await filterCatalog('deepseek-v4.1-flash');
  await text('没有匹配的模型');
  assert.match(await js(`document.querySelector('main').innerText`), /Magpie.*网关/);
  catalog = {items:[...catalogItems, {...catalogItems[1], id:flash, display_name:'Flash'}], writes_enabled:false};
  await click('刷新目录');
  await text('deepseek-v4.1-flash');
  assert.deepEqual(await catalogNames(), ['deepseek-v4.1-flash'], 'Refresh preserves the search and shows only the model name');
  await text('模型授权当前为只读');
  catalog = null;
  await click('刷新目录');
  await text('模型目录暂不可用');
  assert.deepEqual(await catalogNames(), [], 'A failed refresh cannot leave a stale catalog visible');
  catalog = {items:catalogItems, writes_enabled:true};
  await click('重试'); await text('没有匹配的模型');
  await click('重置筛选'); await text('employee-chat');
  assert.deepEqual(await catalogNames(), ['employee-chat', 'other-chat']);
  assert.deepEqual(requests.slice(beforeRefresh), Array(3).fill('GET /api/admin/models'), 'Catalog refresh must not change grants or call other endpoints');
  console.log('PASS: catalog lists short names only, supports exact ID search, and refreshes without changing grants.');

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
    await wait(`!!${button}`, 'Employee row is visible'); await js(`${button}.focus(); ${button}.click()`); await text('员工授权详情');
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
  const groupAlert = `document.querySelector('dialog[open] [role="alert"]')`;
  groupFailure = 'model_group_limit_reached';
  await click('保存模型组'); await wait(`!!${groupAlert}`, 'Group limit is reported');
  assert.match(await js(`${groupAlert}.innerText`), /上限/);
  assert.doesNotMatch(await js(`${groupAlert}.innerText`), /同名/);
  groupFailure = 'model_group_conflict';
  await click('保存模型组'); await text('已存在同名分组');
  assert.doesNotMatch(await js(`${groupAlert}.innerText`), /上限/);
  groupFailure = undefined;
  console.log('PASS: group capacity and duplicate name produce distinct errors without losing the draft.');
  await click('保存模型组');
  await wait(`document.querySelector('[aria-label="模型分组表格"]')?.textContent.includes('团队对话')`, 'Group appears after readback');
  const defaultForm = `document.querySelector('form[aria-label="编辑首次登录默认模型组"]')`;
  const defaultSection = `document.querySelector('[aria-labelledby="first-login-default-title"]')`;
  const enabled = `document.querySelector('input[name="firstLoginEnabled"]')`;
  const option = id => `document.querySelector('input[name="firstLoginModelId"][value="${id}"]')`;
  const choose = async id => {
    await wait(`!!${option(id)} && !${option(id)}.matches(':disabled')`, 'Default model is editable');
    await js(`${option(id)}.click()`);
  };
  const disableDefault = () => js(`${enabled}.click()`);
  const defaultSave = '保存首次登录默认模型组';
  const defaultSaved = '已保存并回读首次登录默认模型组';
  await text('首次登录默认模型组');
  await wait(`!!${defaultForm}`, 'Default editor ready');
  assert.equal(await js(`${defaultSection}.querySelectorAll('select,.v3-terms').length`), 0);
  assert.deepEqual(await js(`Array.from(${defaultForm}.querySelectorAll('[name="firstLoginModelId"]'), e => e.value)`), [A, B]);
  assert.equal(await js(`${enabled}.checked`), false);
  await choose(B);
  assert.equal(await js(`${enabled}.checked`), true);
  await choose(B);
  assert.equal(await js(`${defaultForm}.querySelector('button').disabled`), true,
    'Empty membership cannot silently re-enable enterprise inheritance');
  await choose(B);
  const beforeDefaultSave = requests.length;
  await click(defaultSave);
  await text(defaultSaved);
  assert.deepEqual(firstLoginWrites, [{expected_revision:0, model_ids:[B]}]);
  const defaultWriteIndex = requests.indexOf(`PUT ${firstLoginPath}`, beforeDefaultSave);
  assert.ok(defaultWriteIndex >= beforeDefaultSave && requests.indexOf(`GET ${firstLoginPath}`, defaultWriteIndex + 1) > defaultWriteIndex,
    'Saving the default requires a separate server readback');
  await load();
  await click('模型管理');
  await click('模型组');
  await wait(`${option(B)}?.checked === true`, 'The saved default is restored after page reload');
  defaultFailure = {status:409, code:'model_access_conflict'};
  await disableDefault();
  await click(defaultSave);
  await text('默认模型组配置已变更');
  await wait(`${option(B)}?.checked === true`, 'Conflict readback discards the stale draft');
  assert.equal(await js(`${defaultForm}.querySelector('button').disabled`), true);
  assert.equal(firstLoginWrites.length, 2, 'A conflict never automatically retries PUT');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false);
  defaultFailure = undefined;
  await disableDefault();
  await click(defaultSave);
  await text(defaultSaved);
  assert.deepEqual(firstLoginWrites.at(-1), {expected_revision:2, model_group_id:null}, 'Clearing uses null and the fresh revision');
  assert.equal(await js(`${enabled}.checked`), false);
  assert.equal(await js(`${option(B)}.checked`), false);
  console.log('PASS: first-login default persists, conflicts require reselection, and clearing round-trips null.');

  let releaseDefaultRead;
  defaultReadBarrier = new Promise(resolve => { releaseDefaultRead = resolve; });
  await choose(B);
  await click(defaultSave);
  await wait(`!${defaultForm}`, 'The editor is unavailable until readback finishes');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false,
    'A successful PUT alone is not a confirmed save');
  defaultReadOverride = () => json(503, {error:{code:'model_access_unavailable'}});
  releaseDefaultRead();
  await text('首次登录默认模型组暂不可用');
  assert.equal(await js(`!!${defaultForm}`), false, 'Failed readback cannot reopen a stale editor');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false);
  defaultReadBarrier = undefined;
  defaultReadOverride = undefined;
  const writesBeforeRetry = firstLoginWrites.length;
  await click('重试');
  await wait(`${option(B)}?.checked === true`, 'Retry reads the committed server selection');
  assert.equal(firstLoginWrites.length, writesBeforeRetry, 'Readback retry never repeats the write');

  defaultReadOverride = () => json(200, {...firstLoginDefault, revision:firstLoginDefault.revision + 1});
  await disableDefault();
  await click(defaultSave);
  await text('提交结果尚未确认');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false,
    'A later server revision must not be reported as our confirmed save');
  defaultReadOverride = undefined;
  await click('员工分配'); await click('模型组');
  await wait(`${enabled}?.checked === false`, 'Reload uses the current default revision');
  console.log('PASS: pending, failed and mismatched readback never claim success or replay PUT.');

  defaultFailure = {status:503, code:'model_access_writes_disabled'};
  await choose(B);
  await click(defaultSave);
  await text('首次登录默认模型组当前为只读');
  assert.equal(await js(`${enabled}.disabled`), true, 'A server write-disable rejects further edits');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false);
  defaultFailure = undefined;
  await click('员工分配'); await click('模型组');
  await wait(`${enabled}?.disabled === false`, 'Reopening rechecks the setting');
  defaultFailure = {status:404, code:'not_found'};
  await choose(B); await click(defaultSave);
  await text('默认模型组未保存，请核对模型组和企业模型目录');
  await wait(`${enabled}?.checked === false`, 'Rejected write restores the server selection');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false);
  assert.equal(await js(`${defaultSection}.querySelector('[role="alert"]') !== null`), true);
  defaultFailure = {status:422, code:'model_not_approved'};
  await choose(B); await click(defaultSave);
  await text('默认模型组未保存，请核对模型组和企业模型目录');
  await wait(`${enabled}?.checked === false`, 'An unapproved model cannot change the default');
  defaultFailure = undefined;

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
  const firstGroup = 'f7eecccb-f012-4799-8674-a8d5f307b631';
  employeeAccess = {...employeeAccess, mode:'group', model_group_id:firstGroup, is_first_login_group:true, configured_model_ids:[B],
    effective_model_ids:[], inactive_models:[{model_id:B, reason:'department_rule_unavailable'}],
    department_model_ids:[], group_department_model_ids:[], custom_department_model_ids:[A], requires_explicit_restore:false};
  await reopenPage(); await openEmployee();
  assert.match(await js(`${employeeRow}.innerText`), /首次登录默认模型组/);
  assert.match(await js(`document.querySelector('.model-access-meta').innerText`), /首次登录默认模型组/);
  assert.match(await js(`${employeeForm}.querySelector('[name=modelGroupId] option:checked').textContent`), /首次登录默认模型组/);
  assert.deepEqual(await ids('实际生效模型'), []);
  assert.deepEqual(await ids('当前部门上限'), []);
  await setMode('custom');
  assert.deepEqual(await ids('待保存方式的部门上限'), [A], 'The draft ceiling must not contradict the saved group summary');
  assert.deepEqual(await ids('当前部门上限'), []);
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('input[name="modelId"]'), el => el.value).sort()`), [A, B],
    'A personal draft can choose A even when the saved group has no ceiling; B remains removable');
  await toggle(A);
  assert.equal(await employeeSaveDisabled(), true, 'The inactive group model B must be removed first');
  await toggle(B);
  const editRevision = employeeAccess.revision;
  const escape = async () => {
    for (const type of ['keyDown', 'keyUp']) {
      await cdp.sendCommand('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    }
  };
  const assertLocked = async phase => {
    assert.equal(await js(`document.querySelector('dialog[open] header button').disabled`), true, `Cannot close during ${phase}`);
    await escape();
    assert.equal(await js(`!!document.querySelector('dialog[open]')`), true, `Escape cannot interrupt ${phase}`);
  };
  let releaseWrite;
  writeBarrier = new Promise(resolve => { releaseWrite = resolve; });
  readBarrier = new Promise(resolve => { releaseRead = resolve; });
  await click('保存员工授权'); await text('正在保存…');
  await assertLocked('PUT');
  releaseWrite(); writeBarrier = undefined;
  await text('当前授权尚待回读确认');
  await assertLocked('GET readback');
  releaseRead(); readBarrier = undefined;
  await text('已保存并回读服务器授权');
  assert.deepEqual(employeeWrites.at(-1), {expected_revision:editRevision, expected_department_id:otherDeptId, mode:'custom', model_ids:[A]});
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.deepEqual(await ids('当前部门上限'), [A]);
  console.log('PASS: inactive first-login group can be replaced by an allowed personal list.');

  const beforeBlocked = employeeWrites.length;
  await setMode('group'); await select('modelGroupId', groupId);
  assert.deepEqual(await ids('分组模型'), [A]);
  assert.equal(await employeeSaveDisabled(), true, 'An automatic personal ceiling cannot authorize the same model via a group');
  assert.match(await js(`${employeeForm}.innerText`), /不可分配/);
  await js(`${employeeForm}.requestSubmit()`);
  await setMode('custom');
  assert.deepEqual(await checkedIds(), [A]);
  assert.equal(employeeWrites.length, beforeBlocked);
  console.log('PASS: a personal ceiling cannot authorize the same model through a group.');

  await escape();
  await wait(`!document.querySelector('dialog[open]')`, 'Escape closes the dialog again after readback');
  assert.equal(await js(`document.activeElement === document.querySelector('[data-employee-id="${employeeId}"] button')`), true,
    'Closing after readback restores focus to the employee row');
  console.log('PASS: close and Escape are locked through PUT and GET readback only.');
  const normalAccess = employeeAccess;
  employeeAccess = {...normalAccess, mode:'default', configured_model_ids:null, requires_explicit_restore:true,
    effective_model_ids:[], inactive_models:[{model_id:A, reason:'legacy_grant_missing'}]};
  await openEmployee();
  assert.deepEqual(await ids('实际生效模型'), []);
  assert.equal(await js(`!!${employeeForm}.querySelector('input[name="accessMode"]:checked')`), false,
    'A missing first-login grant must not preselect or claim enterprise inheritance');
  assert.doesNotMatch(await js(`document.querySelector('.model-access-meta').innerText`), /使用企业默认/);
  assert.equal(await employeeSaveDisabled(), true);
  await setMode('default');
  assert.equal(await employeeSaveDisabled(), false, 'The administrator can explicitly restore the default');
  assert.equal(employeeWrites.length, beforeBlocked);
  await click('保存员工授权'); await text('已保存并回读服务器授权');
  assert.deepEqual(employeeWrites.slice(beforeBlocked), [{expected_revision:normalAccess.revision,
    expected_department_id:otherDeptId, mode:'default'}]);
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.equal(await employeeSaveDisabled(), true);
  assert.equal(await js(`${employeeForm}.querySelector('input[name="accessMode"]:checked')?.value`), 'default');
  employeeAccess = normalAccess;
  console.log('PASS: missing authorization requires deliberate default selection, save and readback.');

  catalog = {items:[{...catalogItems[0], capabilities:{text:false, image:true, streaming:true}}, catalogItems[1]], writes_enabled:true};
  employeeAccess = {...normalAccess, effective_model_ids:[], inactive_models:[{model_id:A, reason:'text_not_supported'}]};
  await reopenPage(); await text('employee-chat');
  await click('员工分配');
  await wait(`!!document.querySelector('[data-employee-id="${employeeId}"] button')`, 'Employee with image-only grant');
  await js(`document.querySelector('[data-employee-id="${employeeId}"] button').click()`);
  await wait(`/员工授权详情|模型授权暂不可用/.test(document.querySelector('dialog')?.innerText)`, 'Authorization loaded');
  assert.deepEqual(await ids('已保存配置'), [A], 'A non-text grant must not invalidate the employee access response');
  assert.deepEqual(await ids('实际生效模型'), []);
  assert.deepEqual(await ids('未生效模型'), [A]);
  assert.match(await js(`document.querySelector('[aria-label="未生效模型"]').innerText`), /不支持文本/);
  console.log('PASS: an image-only grant remains configured with an explicit inactive reason.');
  employeeAccess = normalAccess;
  catalog = {items:catalogItems, writes_enabled:false};
  await reopenPage();
  await text('模型授权当前为只读');
  await click('模型组');
  await wait(`${enabled}?.disabled === true`, 'Read-only catalog disables the default editor');
  await text('首次登录默认模型组当前为只读');
  await openEmployee();
  await text('模型授权当前为只读');
  assert.deepEqual(await ids('实际生效模型'), [A]);
  assert.equal(await js(`!!${employeeForm}`), false, 'Write controls are absent when catalog writes are disabled');

  catalog = null;
  await reopenPage(); await text('模型目录暂不可用');
  assert.equal(await js(`document.querySelector('main').innerText.includes('目录中没有可分配的模型')`), false);
  await click('模型组');
  await wait(`${enabled}?.disabled === true`, 'An unavailable catalog disables default-setting writes');
  await openEmployee(); await text('模型目录暂不可用');
  assert.deepEqual(await ids('已保存配置'), [A]);
  assert.equal(await js(`!!${employeeForm}`), false, 'Missing catalog disables editing even when access can be read');

  catalog = {items:[], writes_enabled:true};
  await reopenPage(); await text('目录中没有可分配的模型');
  assert.equal(await js(`document.querySelector('main').innerText.includes('模型目录暂不可用')`), false);
  console.log('PASS: writes disabled, catalog unavailable, and confirmed empty catalog are distinct.');
  await click('模型组');
  await wait(`!!${enabled}`, 'Empty catalog still shows the default state');
  assert.equal(await js(`${defaultForm}.querySelectorAll('[name="firstLoginModelId"]').length`), 0);
  assert.equal(await js(`${defaultForm}.querySelector('button').disabled`), true);
  catalog = {items:catalogItems, writes_enabled:true};
  firstLoginDefault = {revision:5, model_group_id:groupId};
  await reopenPage(); await click('模型组');
  await wait(`${option(A)}?.checked === true`, 'Legacy ID-only defaults resolve through the manual groups');
  await choose(B);
  defaultReadOverride = () => json(200, {...firstLoginDefault, model_ids:[A]});
  await click(defaultSave); await text('提交结果尚未确认');
  assert.deepEqual(firstLoginWrites.at(-1), {expected_revision:5, model_ids:[A, B]});
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false,
    'A different model membership at the same revision cannot confirm a save');
  defaultReadOverride = undefined;
  catalog = {items:[catalogItems[0]], writes_enabled:true};
  await reopenPage(); await click('模型组'); await text('已移出目录');
  assert.equal(await js(`${defaultForm}.querySelector('button').disabled`), true);
  await js(`Array.from(${defaultForm}.querySelectorAll('label')).find(label => label.textContent.includes('已移出目录')).querySelector('input').click()`);
  assert.equal(await js(`${defaultForm}.querySelector('button').disabled`), false,
    'Removing an unavailable model allows the approved remaining selection');
  catalog = {items:catalogItems, writes_enabled:true};
  firstLoginDefault = {revision:6, model_group_id:'missing-group'};
  await reopenPage(); await click('模型组');
  await wait(`${enabled}?.checked === true`, 'An unavailable saved group is distinct from disabled');
  await text('当前默认模型组已不可用');
  await disableDefault(); await click(defaultSave); await text(defaultSaved);
  assert.deepEqual(firstLoginWrites.at(-1), {expected_revision:6, model_group_id:null}, 'An unavailable saved group can be explicitly cleared');
  for (const malformed of [{revision:1.5, model_group_id:null}, {revision:-1, model_group_id:null},
    {revision:'7', model_group_id:null}, {revision:7}, {revision:7, model_group_id:''},
    {revision:7, model_group_id:null, model_ids:[A]}, {revision:7, model_group_id:'snapshot', model_ids:[]},
    {revision:7, model_group_id:'snapshot', model_ids:[false]}]) {
    defaultReadOverride = () => json(200, malformed);
    await click('员工分配'); await click('模型组');
    await text('首次登录默认模型组暂不可用');
    assert.equal(await js(`!!${defaultForm}`), false, 'Malformed setting responses must never enable writes');
  }
  defaultReadOverride = undefined;
  await click('重试');
  await wait(`${enabled}?.checked === false`, 'A valid setting read can recover');

  defaultReadBarrier = new Promise(resolve => { releaseDefaultRead = resolve; });
  await click('员工分配'); await click('模型组');
  await wait(`${defaultSection}?.getAttribute('aria-busy') === 'true'`, 'Initial loading is announced');
  assert.equal(await js(`!!${defaultForm}`), false, 'Initial loading cannot overwrite the default');
  releaseDefaultRead(); defaultReadBarrier = undefined;
  await wait(`${enabled}?.disabled === false`, 'A completed read enables selection');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'),
    'Default model choices fit a phone-width viewport');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');

  defaultFailure = {status:503, code:'model_access_unavailable'};
  await choose(B); await click(defaultSave); await text('提交结果尚未确认');
  await wait(`${enabled}?.checked === false`, 'A failed PUT refreshes the existing setting');
  assert.equal(await js(`${defaultSection}.innerText.includes(${JSON.stringify(defaultSaved)})`), false);
  defaultFailure = {status:403, code:'csrf_invalid'};
  await choose(B); await click(defaultSave);
  await text('无权限访问');
  assert.equal(await js(`!!${defaultForm}`), false, 'A forbidden write removes the editor even if GET remains allowed');
  defaultFailure = {status:401, code:'admin_session_required'};
  await click('员工分配'); await click('模型组');
  await choose(B); await click(defaultSave);
  await wait('!!document.querySelector("form [name=username]")', 'A current default-setting 401 expires the session');
  defaultFailure = undefined;
  console.log('PASS: first-login default validates responses, blocks unavailable groups, supports recovery, fits mobile and handles 401/403/404/422/503.');
};
