const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');

const legacyId = '857caeaa-7885-4536-b96f-f9ff1874e221';
const releaseId = 'dcc55a70-fdb5-4d91-a946-eefd1366effd';
const supportId = '8527e2bc-e2b3-438e-8483-f8550c02c070';
const otherSupportId = '8527e2bc-e2b3-438e-9483-f8550c02c070';
const submissionId = 'e7a4fa12-6aa5-4bdf-8bcb-fef021adfa55';
const correctionId = '9daa910d-b606-422d-9120-b99af8c6b80b';
const submittedAt = '2026-12-10T09:00:00Z';
const privateMarker = 'fixture-private-metadata';
const legacy = {id: legacyId, skill_name: 'legacy-skill', version: '1.2.3', department_ids: [supportId],
  status: 'published', published_at: submittedAt, signature: privateMarker};
const departments = [{id: supportId, name: '客服部'}, {id: otherSupportId, name: '客服部'}];
const csrf = 'fixture-csrf';
// A native ZIP containing only a synthetic root SKILL.md.
const syntheticZip = 'UEsDBBQAAAAAAAAAil3qbPNrPgAAAD4AAAAIAAAAU0tJTEwubWQtLS0KbmFtZTogZml4dHVyZS1za2lsbApkZXNjcmlwdGlvbjogU3ludGhldGljIHRlc3Qgc2tpbGwKLS0tClBLAQIUAxQAAAAAAAAAil3qbPNrPgAAAD4AAAAIAAAAAAAAAAAAAACAAQAAAABTS0lMTC5tZFBLBQYAAAAAAQABADYAAABkAAAAAAA=';
const bytes = Buffer.from(syntheticZip, 'base64');
const base = {id: submissionId, skill_name: 'fixture-skill', version: '2.0+test', description: 'Synthetic test skill',
  status: 'pending', submitted_at: submittedAt, size_bytes: bytes.length, sha256: require('node:crypto').createHash('sha256').update(bytes).digest('hex'),
  content_passed: null, security_passed: null, rejection_reason: null, release_id: null};

module.exports = async ({serve, origin, js, wait, text, click, fill, load, win}) => {
  let role = 'admin', releases = [legacy], submissions = [], releaseFault = 0, publishFault;
  let expectedScope = [otherSupportId], returnedScope, denyReview = false;
  let packageReads = 0, finishUpload, expectedBytes = bytes.length, uploadFault = 0;
  const writes = [], logs = [];
  win.webContents.on('console-message', event => logs.push(event.message));
  const root = '/api/admin/skills';
  serve(async req => {
    const path = new URL(req.url).pathname;
    if (path === '/api/admin/auth/me') return json(200, {csrf_token: csrf, role});
    if (path === '/api/admin/departments') return json(200, {items: departments});
    if (req.method === 'GET') {
      if (path === root) return json(releaseFault || 200, {items: releases});
      if (path === `${root}/submissions`) return json(200, {items: submissions});
      if (path === `${root}/submissions/${submissionId}/package`) {
        assert.equal(role, 'admin'); packageReads++;
        return new Response(bytes, {headers: {'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="review.zip"'}});
      }
      if (['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(path)) return json(503, {});
    }
    assert.equal(req.method, 'POST'); assert.equal(role, 'admin');
    assert.equal(req.headers.get('Origin'), origin); assert.equal(req.headers.get('X-CSRF-Token'), csrf);
    writes.push(path);
    if (path === root) {
      const body = await req.json();
      assert.deepEqual(Object.keys(body).sort(), ['package_base64', 'version']);
      assert.equal(Buffer.byteLength(body.package_base64, 'base64'), expectedBytes);
      if (expectedBytes === bytes.length) assert.equal(body.package_base64, syntheticZip);
      if (uploadFault) return json(uploadFault, {error: {input: privateMarker}});
      if (!submissions.length) await new Promise(resolve => { finishUpload = resolve; });
      const submission = {...base, id: submissions.length ? correctionId : submissionId, version: body.version};
      submissions.unshift(submission);
      return json(201, submission);
    }
    if (path === `${root}/${releaseId}/withdraw`) {
      assert.equal(req.body, null);
      submissions[0].status = releases[0].status = 'withdrawn';
      return json(200, releases[0]);
    }
    const submission = submissions.find(item => path.startsWith(`${root}/submissions/${item.id}/`));
    assert.ok(submission && submission.status === 'pending');
    const body = await req.json();
    const action = path.split('/').pop();
    if (action === 'content-review' || action === 'security-review') {
      assert.deepEqual(Object.keys(body), ['passed']); assert.equal(typeof body.passed, 'boolean');
      if (denyReview) return json(403, {});
      submission[action === 'content-review' ? 'content_passed' : 'security_passed'] = body.passed;
    } else if (action === 'reject') {
      assert.deepEqual(body, {reason: '需补充安全说明'}); submission.status = 'rejected'; submission.rejection_reason = body.reason;
    } else if (action === 'publish') {
      assert.equal(submission.content_passed && submission.security_passed, true);
      assert.deepEqual(body, {department_ids: expectedScope});
      if (publishFault) return json(503, {error: {code: publishFault, input: privateMarker}});
      submission.status = 'published'; submission.release_id = releaseId;
      releases = [{...legacy, id: releaseId, skill_name: submission.skill_name, version: submission.version,
        department_ids: returnedScope ?? body.department_ids}, legacy];
    } else throw Error(`Unexpected action ${action}`);
    return json(200, submission);
  });
  const open = async () => { await load(`/?session=${role}#/skills`); await text('legacy-skill'); };
  const selectFile = (name = 'synthetic.zip', size = bytes.length) => js(`{
    const input = document.querySelector('[name=package]'), transfer = new DataTransfer();
    const bytes = Uint8Array.from(atob(${JSON.stringify(syntheticZip)}), b => b.charCodeAt(0));
    transfer.items.add(new File([bytes.slice(0, ${size}), new Uint8Array(Math.max(0, ${size} - bytes.length))], ${JSON.stringify(name)}));
    input.files = transfer.files; input.dispatchEvent(new Event('change', {bubbles:true}));
  }`);
  const hasAction = label => js(`[...document.querySelectorAll('main button, main a')].some(b => !b.disabled && b.textContent.trim() === ${JSON.stringify(label)})`);
  const openSubmission = async version => {
    await wait(`[...document.querySelectorAll('tbody tr')].some(row => row.cells[1]?.textContent === ${JSON.stringify(version)})`, 'Missing submission ' + version);
    await js(`[...document.querySelectorAll('tbody tr')].find(row => row.cells[1]?.textContent === ${JSON.stringify(version)}).querySelector('button').click()`);
    await wait(`!!document.querySelector('dialog[open]')`, 'Missing submission detail');
  };
  const scopedReview = async (label, outcome) => {
    const target = `[...document.querySelectorAll('dialog fieldset')].find(group => group.querySelector('legend')?.textContent === ${JSON.stringify(label)})`;
    await wait(`${target} && [...${target}.querySelectorAll('button')].some(b => !b.disabled && b.textContent === ${JSON.stringify(outcome)})`, 'Missing review action');
    await js(`[...${target}.querySelectorAll('button')].find(b => b.textContent === ${JSON.stringify(outcome)}).click()`);
    await wait(`${target}?.querySelector('output')?.textContent === ${JSON.stringify(outcome === '通过' ? '已通过' : '未通过')}`, 'Review outcome was not recorded');
  };
  await open();
  assert.equal(await js('document.querySelector("main time").dateTime'), submittedAt);
  await click('AI 工作台预览'); await text('legacy-skill');
  await click('提交审核记录'); await text('暂无提交记录');
  await click('新建 Skill');
  const cdp = win.webContents.debugger; cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width: 360, height: 740, deviceScaleFactor: 1, mobile: false});
  assert.equal(await js('document.documentElement.scrollWidth'), await js('document.documentElement.clientWidth'));
  assert.ok(await js(`(() => {const r = document.querySelector('[name=package]').getBoundingClientRect(); return r.left >= 16 && r.right <= innerWidth - 16 && r.height >= 44;})()`));
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  assert.equal(await js(`!!document.querySelector('[name=department_ids]')`), false);
  await selectFile('wrong.txt'); await click('提交审核'); await text('请选择原生 Skill ZIP');
  for (const size of [0, 4194305]) { await selectFile('fixture.zip', size); await click('提交审核'); await text('ZIP 文件大小'); }
  await selectFile(); await fill('version', '?invalid'); await click('提交审核'); await text('请填写有效版本');
  await fill('version', base.version); expectedBytes = 4194304; uploadFault = 422;
  await selectFile('fixture.zip', expectedBytes); await click('提交审核'); await text('未通过校验');
  expectedBytes = bytes.length; uploadFault = 0; await selectFile();
  await js(`{const b = document.querySelector('dialog button[type=submit]'); b.click(); b.click();}`);
  for (let i = 0; i < 100 && !finishUpload; i++) await delay(20);
  assert.ok(finishUpload); finishUpload();
  await text('审核中'); assert.equal(writes.filter(path => path === root).length, 2);
  await click('AI 工作台预览'); await text('legacy-skill'); assert.equal(await js(`document.querySelector('main').innerText.includes('fixture-skill')`), false);
  await click('提交审核记录'); await openSubmission(base.version);
  assert.equal(await hasAction('通过并发布'), false); assert.equal(packageReads, 0);
  assert.ok(await js(`document.querySelector('dialog').innerText.includes('${base.sha256}')`));
  let downloadUrl;
  win.webContents.session.once('will-download', (event, item) => {
    event.preventDefault(); downloadUrl = item.getURL();
  });
  await click('下载审核包');
  for (let i = 0; i < 100 && !downloadUrl; i++) await delay(20);
  assert.equal(downloadUrl, `${origin}${root}/submissions/${submissionId}/package`);
  assert.equal(packageReads, 1);
  denyReview = true; await click('通过'); await text('无权限内容审核');
  assert.equal(await hasAction('通过并发布'), false); assert.equal(submissions[0].content_passed, null);
  denyReview = false;
  await scopedReview('内容审核', '通过'); assert.equal(await hasAction('通过并发布'), false);
  await scopedReview('安全复核', '不通过'); assert.equal(await hasAction('通过并发布'), false);
  const before = writes.length; await fill('reason', '  '); await click('驳回'); await text('请填写驳回理由'); assert.equal(writes.length, before);
  await fill('reason', ' 需补充安全说明 '); await click('驳回'); await text('已驳回');
  await openSubmission(base.version); await text('需补充安全说明'); assert.equal(await hasAction('通过并发布'), false); await click('关闭');
  await click('新建 Skill'); await fill('version', '2.1'); await selectFile(); await click('提交审核'); await openSubmission('2.1');
  assert.equal(await js(`[...document.querySelectorAll('dialog output')].every(o => o.textContent === '未审核')`), true);
  await scopedReview('安全复核', '通过'); assert.equal(await hasAction('通过并发布'), false);
  await scopedReview('内容审核', '通过');
  await wait(`document.querySelectorAll('[name=department_ids]').length === 2`, 'Both departments available after dual approval');
  for (const id of [supportId, otherSupportId]) assert.ok(await js(`document.querySelector('[value="${id}"]').labels[0].textContent.includes('${id}')`));
  assert.equal(await hasAction('通过并发布'), false);
  await js(`document.querySelector('[value="${otherSupportId}"]').click()`);
  publishFault = 'skill_signing_not_configured'; await click('通过并发布'); await text('尚未配置 Skill 签名');
  publishFault = 'audit_unavailable'; await click('通过并发布'); await text('发布结果未确认');
  assert.equal(submissions[0].status, 'pending'); assert.equal(releases.length, 1);
  await wait(`!!document.querySelector('[value="${otherSupportId}"]')`, 'Refresh must read the pending submission back');
  await js(`document.querySelector('[value="${otherSupportId}"]').click()`);
  publishFault = null;
  for (const mismatched of [[supportId], [], [otherSupportId, supportId], [otherSupportId, otherSupportId]]) {
    returnedScope = mismatched;
    await click('通过并发布'); await text('发布结果未确认');
    await wait(`document.querySelector('dialog')?.innerText.includes('已发布') && !document.querySelector('[name=department_ids]')`, 'Terminal submission must stop accepting decisions');
    assert.equal(await js(`document.querySelector('main').innerText.includes('发布成功')`), false);
    await click('关闭');
    // Reset the isolated fixture for the next response contract case.
    Object.assign(submissions[0], {status: 'pending', release_id: null}); releases = [legacy];
    await click('刷新列表');
    await wait(`document.querySelector('tbody tr')?.innerText.includes('审核中')`, 'Reload pending fixture');
    await openSubmission('2.1');
    await js(`document.querySelector('[value="${otherSupportId}"]').click()`);
  }
  await js(`document.querySelector('[value="${supportId}"]').click()`);
  expectedScope = [otherSupportId, supportId]; returnedScope = [supportId, otherSupportId];
  const priorPublishes = writes.length; await click('通过并发布'); await text('发布成功'); assert.equal(writes.length, priorPublishes + 1);
  await click('Skill 列表'); await text('2.1'); await click('撤回'); await text(otherSupportId); await click('取消');
  await click('撤回'); await click('确认撤回'); await text('撤回成功'); await text('已下架');
  await click('AI 工作台预览'); await text('legacy-skill'); assert.equal(await js(`document.querySelector('main').innerText.includes('fixture-skill')`), false);
  await click('提交审核记录'); await text('已下架'); await text('已驳回');
  role = 'readonly'; submissions.unshift({...base, id:'18042614-2630-4db4-8c13-d61988983bff', version:'3.0'}); await open();
  assert.equal(await hasAction('新建 Skill'), false); assert.equal(await hasAction('撤回'), false);
  await click('提交审核记录'); await openSubmission('3.0');
  for (const label of ['通过', '不通过', '驳回', '通过并发布', '下载审核包']) assert.equal(await hasAction(label), false);
  await click('关闭'); await click('Skill 列表'); releaseFault = 503; await click('刷新列表'); await text('暂不可用');
  releaseFault = 403; await click('重试'); await text('无权限访问');
  releaseFault = 401; await click('刷新列表'); await text('管理会话已过期');
  assert.equal(logs.some(message => message.includes(privateMarker) || message.includes(syntheticZip)), false);
  console.log('PASS: pending submission, manual ZIP download, independent review outcomes, rejection, scoped publication, withdrawal and read-only sessions.');
};
