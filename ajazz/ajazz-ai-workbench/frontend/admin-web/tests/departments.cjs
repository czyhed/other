const assert = require('node:assert/strict');
const {json} = require('./run.cjs');

module.exports = async ({serve, load, click, text, js, wait, fill, requests, origin}) => {
  const mapped = {id:'2d51ac0f-0960-474d-a1b8-18247637d886', name:'质检部', source:'dingtalk'};
  const local = {id:'ddc87c87-2a04-449c-80d8-67dead1beda2', name:'质检部', source:'local'};
  const departments = [mapped];
  const csrf = 'department-test';
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (path === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    if (path === '/api/admin/auth/me') return json(200, {role:'admin', csrf_token:csrf});
    if (path === '/api/admin/models') return json(200, {items:[], writes_enabled:false});
    if (path === '/api/admin/model-groups') return json(200, {items:[]});
    if (path === '/api/admin/employees') return json(200, {items:[], total:0});
    if (path === '/api/admin/departments' && req.method === 'GET') return json(200, {items:departments});
    if (path === '/api/admin/departments' && req.method === 'POST') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      if (body.name === '占用') return json(409, {error:{code:'department_name_conflict'}});
      assert.deepEqual(body, {name:'质检部'});
      departments.push(local);
      return json(201, local);
    }
    const row = departments.find(dept => path === `/api/admin/departments/${dept.id}/model-access`);
    if (row && req.method === 'GET') return json(200, {department_id:row.id, revision:0,
      configured_model_ids:[], effective_model_ids:[], inactive_models:[]});
    throw Error(`Unexpected request: ${req.method} ${path}`);
  });
  await load('/#/models');
  await click('部门分配');
  await text('质检部');
  await click('新建本地部门');
  await text('不会同步到钉钉');
  await text('新员工');
  await text('待分配');
  await text('同名');
  await text('改部门');
  await text('再次扫码');
  const start = requests.length;
  await fill('departmentName', '   ');
  await click('创建部门');
  await text('请输入部门名称');
  assert.equal(requests.slice(start).filter(req => req.startsWith('POST')).length, 0);
  await fill('departmentName', '占用');
  await click('创建部门');
  await text('已存在同名本地部门');
  const retry = requests.length;
  await fill('departmentName', ' 质检部 ');
  await click('创建部门');
  const row = id => `document.querySelector('[data-department-id="${id}"]')`;
  await wait(`${row(local.id)}?.innerText.includes('本地')`, 'Local source appears after department readback');
  assert.match(await js(`${row(mapped.id)}.innerText`), /钉钉/);
  assert.equal(await js(`${row(local.id)}.querySelector('td.v3-numeric').innerText`), '0');
  await click('员工分配');
  const option = id => `document.querySelector('option[value="${id}"]')`;
  await wait(`${option(local.id)}?.textContent.includes('本地')`, 'The employee filter distinguishes same-name departments');
  assert.match(await js(`${option(mapped.id)}.textContent`), /钉钉/);
  const writes = requests.slice(retry).filter(req => !req.startsWith('GET '));
  assert.deepEqual(writes, ['POST /api/admin/departments']);
  assert.ok(requests.indexOf('GET /api/admin/departments', retry) > requests.indexOf(writes[0], retry));
  console.log('PASS: local department creation, name conflict, DingTalk distinction, readback without assignment writes.');
};
