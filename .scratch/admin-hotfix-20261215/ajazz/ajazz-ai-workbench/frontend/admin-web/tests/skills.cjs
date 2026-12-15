const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');

const releaseId = '857caeaa-7885-4536-b96f-f9ff1874e221';
const supportId = '8527e2bc-e2b3-438e-8483-f8550c02c070';
const productId = 'd734441a-850e-477b-beca-d44b12b76ed4';
const publishedAt = '2026-12-10T09:00:00Z';
const privateMarker = 'fixture-private-metadata';
const release = {
  id: releaseId, enterprise_id: privateMarker, skill_name: 'fixture-skill', description: privateMarker,
  version: '1.2.3', department_ids: [supportId, productId], status: 'published',
  sha256: 'c'.repeat(64), signature: privateMarker, signing_key_id: privateMarker, public_key: privateMarker,
  size_bytes: 201, published_at: publishedAt, source: 'company',
  download_url: `/api/workbench/skills/${releaseId}/download`,
};
const departments = [{id: supportId, name: '客服部'}, {id: productId, name: '产品部'}];

const csrf = 'fixture-csrf';
// A native ZIP containing only a synthetic root SKILL.md.
const syntheticZip = 'UEsDBBQAAAAAAAAAil3qbPNrPgAAAD4AAAAIAAAAU0tJTEwubWQtLS0KbmFtZTogZml4dHVyZS1za2lsbApkZXNjcmlwdGlvbjogU3ludGhldGljIHRlc3Qgc2tpbGwKLS0tClBLAQIUAxQAAAAAAAAAil3qbPNrPgAAAD4AAAAIAAAAAAAAAAAAAACAAQAAAABTS0lMTC5tZFBLBQYAAAAAAQABADYAAABkAAAAAAA=';

module.exports = async ({serve, origin, js, wait, text, click, fill, load, win}) => {
  let releases = [release], listReads = 0, publishCount = 0, publishFault = null, withdrawCount = 0;
  let holdPublish = true, finishPublish, listFault = 0, expectedUploadSize;
  let expectedScope = [supportId, productId];
  const browserLogs = [];
  win.webContents.on('console-message', event => browserLogs.push(event.message));
  const published = {...release, id: 'dcc55a70-fdb5-4d91-a946-eefd1366effd', version: '2.0+test',
    department_ids: [productId, supportId]}; // The server may return the same scope in another order.
  published.download_url = `/api/workbench/skills/${published.id}/download`;
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (path === '/api/admin/auth/me') return json(200, {csrf_token: csrf, role: 'admin'});
    if (req.method === 'GET' && ['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    if (path === '/api/admin/departments') return json(200, {items: departments});
    if (path === '/api/admin/skills' && req.method === 'GET') {
      listReads++;
      if (listFault) return json(listFault, {error: {code: privateMarker}});
      return json(200, {items: releases});
    }
    if (path === '/api/admin/skills' && req.method === 'POST') {
      publishCount++;
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('X-CSRF-Token'), csrf);
      const body = await req.json();
      assert.deepEqual(Object.keys(body).sort(), ['department_ids', 'package_base64', 'version']);
      if (expectedUploadSize) assert.equal(Buffer.byteLength(body.package_base64, 'base64'), expectedUploadSize);
      else assert.equal(body.package_base64 === syntheticZip, true, 'Upload must preserve the synthetic ZIP bytes');
      assert.equal(body.version, published.version);
      assert.deepEqual(body.department_ids, expectedScope);
      if (holdPublish) await new Promise(resolve => { finishPublish = resolve; });
      if (publishFault) return json(publishFault.status, {error: {code: publishFault.code, input: privateMarker}});
      releases = [published, release];
      return json(201, published);
    }
    if (path === `/api/admin/skills/${published.id}/withdraw` && req.method === 'POST') {
      withdrawCount++;
      assert.equal(req.headers.get('Origin'), origin);
      assert.equal(req.headers.get('X-CSRF-Token'), csrf);
      assert.equal(req.body, null);
      const withdrawn = {...published, status: 'withdrawn'};
      releases = [withdrawn, release];
      return json(200, withdrawn);
    }
    throw Error(`Unexpected skills request: ${req.method} ${path}`);
  });

  await load();
  await click('Skill 管理');
  await text('fixture-skill');
  await wait(`['1.2.3', '客服部', '产品部', '已发布'].every(value => document.querySelector('tbody')?.innerText.includes(value))`, 'Missing release metadata');
  assert.equal(await js('document.querySelector("main time")?.dateTime'), publishedAt);
  assert.equal(await js(`document.querySelector('main').innerText.includes(${JSON.stringify(privateMarker)})`), false);

  const selectFile = (name, data, size) => js(`{
    const input = document.querySelector('[name=package]');
    const transfer = new DataTransfer();
    const bytes = Uint8Array.from(atob(${JSON.stringify(data)}), byte => byte.charCodeAt(0));
    const size = ${size ?? 'bytes.length'};
    transfer.items.add(new File([bytes, new Uint8Array(size - bytes.length)], ${JSON.stringify(name)}, {type: 'application/zip'}));
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', {bubbles: true}));
  }`);
  const chooseDepartments = () => js(`for (const department of document.querySelectorAll('[name=department_ids]')) department.click()`);
  const rawMax = 4_194_304;
  await click('AI 工作台预览'); await text('AI 工作台的可用 Skill');
  await wait(`document.querySelector('.v3-skill-card')?.textContent.includes('fixture-skill')`, 'Published Skill appears in the preview');
  await click('Skill 列表');
  const openNew = async () => {
    await click('新建 Skill');
    await wait(`!!document.querySelector('dialog[open] [name=package]')`, 'Missing native ZIP input');
  };
  await openNew();
  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width: 360, height: 740, deviceScaleFactor: 1, mobile: false});
  assert.equal(await js('innerWidth'), 360);
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'),
    'Narrow page must keep horizontal overflow inside the table');
  assert.ok(await js(`(() => {
    const field = document.querySelector('[name=package]').getBoundingClientRect();
    return field.left >= 16 && field.right <= document.documentElement.clientWidth - 16 && field.height >= 44;
  })()`), 'ZIP picker must fit and provide a comfortable target at narrow widths');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  await fill('version', published.version);
  await selectFile(`${privateMarker}.txt`, syntheticZip);
  await click('核对发布信息');
  await text('请选择原生 Skill ZIP 文件。');
  for (const size of [0, rawMax + 1]) {
    await selectFile('synthetic.zip', size === 0 ? '' : syntheticZip, size);
    await click('核对发布信息');
    await text('ZIP 文件大小须大于 0 且不超过 4 MiB。');
  }
  await selectFile('synthetic.zip', syntheticZip);
  await fill('version', '?invalid');
  await click('核对发布信息');
  await text('请填写有效版本');
  await fill('version', published.version);
  await click('核对发布信息');
  await text('请选择 1 至 200 个目标部门。');
  assert.equal(await js('document.querySelector("dialog[open] h2")?.textContent'), '新建 Skill');
  assert.equal(publishCount, 0);
  await chooseDepartments();
  await click('核对发布信息');
  await text('确认发布 Skill');
  await wait(`['2.0+test', '客服部', '产品部'].every(value => document.querySelector('dialog[open]')?.innerText.includes(value))`, 'Publish review must identify the chosen version and departments');
  assert.equal(publishCount, 0, 'Review must precede upload');
  await click('取消');
  assert.equal(publishCount, 0, 'Cancelling the review must keep the draft without sending it');
  await click('核对发布信息');
  await js(`{
    const confirmation = document.querySelector('dialog[open] > .v3-form .v3-dialog-actions button:last-child');
    confirmation.click();
    confirmation.click();
  }`);
  await wait(`document.querySelector('dialog[open] > .v3-form .v3-dialog-actions button:last-child')?.disabled === true`, 'Pending publication must disable confirmation');
  for (let i = 0; i < 100 && !finishPublish; i++) await delay(20);
  assert.ok(finishPublish, 'The upload must reach the API');
  holdPublish = false;
  finishPublish();
  await text('发布成功');
  await wait(`document.querySelector('tbody')?.innerText.includes('2.0+test')`, 'New version must appear in the refreshed release list');
  assert.equal(listReads, 2);
  assert.equal(publishCount, 1);

  publishFault = {status: 409, code: 'skill_version_exists'};
  await openNew();
  await selectFile(`${privateMarker}.zip`, syntheticZip);
  await fill('version', published.version);
  await js(`for (const department of document.querySelectorAll('[name=department_ids]')) department.click()`);
  await click('核对发布信息');
  await click('确认发布');
  await text('该 Skill 版本已存在，请使用新版本。');
  assert.equal(publishCount, 2);
  assert.equal(await js(`document.querySelector('main').innerText.includes('发布成功')`), false);

  publishFault = {status: 503, code: 'skill_signing_not_configured'};
  await click('核对发布信息');
  await click('确认发布');
  await text('服务端尚未配置 Skill 签名，暂时无法发布。');
  assert.equal(publishCount, 3);
  assert.equal(listReads, 2);
  assert.equal(await js(`document.querySelector('main').innerText.includes('发布成功')`), false);
  assert.equal(await js(`document.querySelector('[role=alert]').innerText.includes(${JSON.stringify(privateMarker)})`), false);

  await click('关闭');
  const startWithdraw = async () => {
    await click('撤回');
    await wait(`['fixture-skill', '2.0+test', '客服部', '产品部'].every(value => document.querySelector('dialog[open]')?.innerText.includes(value))`, 'Withdrawal confirmation must identify the selected Skill and version');
  };
  await startWithdraw();
  await click('取消');
  assert.equal(withdrawCount, 0);
  await startWithdraw();
  await click('确认撤回');
  await text('撤回成功');
  await wait(`document.querySelector('tbody tr')?.innerText.includes('已撤回')`, 'Withdrawn status must appear in the refreshed list');
  assert.equal(withdrawCount, 1);
  assert.equal(listReads, 3);
  assert.equal(await js(`Array.from(document.querySelectorAll('tbody tr:first-child button')).some(button => button.textContent.trim() === '撤回')`), false);

  // At the exact raw size limit the server still owns native archive validation.
  expectedUploadSize = rawMax;
  publishFault = {status: 422, code: 'invalid_skill_package'};
  await openNew();
  await selectFile(`${privateMarker}.zip`, syntheticZip, rawMax);
  await fill('version', published.version);
  await chooseDepartments();
  await click('核对发布信息');
  await click('确认发布');
  await text('发布请求未通过校验');
  assert.equal(publishCount, 4);

  expectedUploadSize = undefined;
  publishFault = {status: 503, code: 'service_unavailable'};
  await selectFile(`${privateMarker}.zip`, syntheticZip);
  await click('核对发布信息');
  await click('确认发布');
  await text('发布结果未确认');
  await wait(`document.querySelector('tbody tr')?.innerText.includes('已撤回')`, 'An unconfirmed result must trigger a list read-back');
  assert.equal(listReads, 4);
  assert.equal(publishCount, 5);
  assert.equal(await js(`document.querySelector('main').innerText.includes('尚未配置 Skill 签名')`), false);

  await click('关闭');
  const otherSupportId = '8527e2bc-e2b3-438e-9483-f8550c02c070';
  departments.push({id: otherSupportId, name: '客服部'});
  publishFault = null;
  expectedScope = [otherSupportId];
  published.department_ids = [otherSupportId];
  published.version = '3.0';
  await click('刷新列表');
  await openNew();
  const choices = await js(`Array.from(document.querySelectorAll('[name=department_ids]'), box => box.labels[0].innerText)`);
  assert.ok(choices[0].includes(supportId) && choices[2].includes(otherSupportId), `Ambiguous choices: ${choices}`);
  assert.equal(choices[1], '产品部');
  await selectFile('synthetic.zip', syntheticZip);
  await fill('version', published.version);
  await js(`document.querySelector('[value="${otherSupportId}"]').click()`);
  await click('核对发布信息'); await text('确认发布 Skill');
  const reviewScope = () => js(`document.querySelector('dialog[open] dl dd:last-child').innerText`);
  assert.equal(await reviewScope(), choices[2]);
  await click('确认发布'); await text('发布成功');
  await wait(`document.querySelector('tbody tr')?.innerText.includes('${otherSupportId}')`, 'List must identify the published department');
  await click('撤回'); await text('确认撤回 Skill');
  assert.equal(await reviewScope(), choices[2]);
  await click('取消');
  console.log('PASS: same-name departments stay distinct through Skill selection, review, POST, list and withdrawal review.');
  async function rejectScope(version, returnedIds) {
    const reads = listReads;
    expectedScope = [supportId, productId];
    published.version = version;
    published.department_ids = returnedIds;
    await openNew();
    await selectFile('synthetic.zip', syntheticZip);
    await fill('version', version);
    for (const id of expectedScope) await js(`document.querySelector('[value="${id}"]').click()`);
    await click('核对发布信息'); await click('确认发布');
    await wait(`!!document.querySelector('.v3-notice, .v3-warning')`, 'Missing publication result');
    const result = await js(`document.querySelector('main').innerText`);
    assert.ok(!result.includes('发布成功') && result.includes('发布结果未确认'), `Accepted incorrect scope for ${version}`);
    await wait(`document.querySelector('tbody tr')?.innerText.includes('${version}')`, 'Unconfirmed scope needs a list read-back');
    assert.ok(listReads > reads);
    await click('关闭');
  }
  await rejectScope('3.1', [otherSupportId, productId]);
  await rejectScope('3.2', [supportId, productId, otherSupportId]);
  await rejectScope('3.3', [supportId]);
  await rejectScope('3.4', [supportId, productId, productId]);
  console.log('PASS: publication accepts reordered IDs but rejects missing, extra, repeated or substituted departments.');
  listFault = 503;
  await click('刷新列表');
  await text('暂不可用');
  assert.equal(await js('!!document.querySelector("main table")'), false);
  listFault = 403;
  await click('重试');
  await text('无权限访问');
  listFault = 0;
  releases = [];
  await load();
  await click('Skill 管理');
  await text('暂无企业 Skill');
  listFault = 401;
  await click('刷新列表');
  await text('管理会话已过期');
  assert.equal(await js('!!document.querySelector("nav")'), false);
  assert.equal(browserLogs.some(message => message.includes(privateMarker) || message.includes(syntheticZip)), false,
    'Private fixture inputs and ZIP bytes must stay out of browser logs');
  console.log('PASS: skills list/read-back, reviewed publish and withdrawal, raw ZIP limits, duplicate prevention, safe errors and session expiry (FastAPI-shaped loopback API).');
};
