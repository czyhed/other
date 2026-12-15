const assert = require('node:assert/strict');

module.exports = async ({load, serve, click, text, requests}) => {
  const record = {id: 8, category: 'auth', action: 'login', actor_id: 'local-operator', actor_role: 'admin',
    result: 'success', resource_type: 'session', resource_id: null, request_id: 'local-request',
    ip: '192.0.2.1', created_at: '2026-12-01T12:00:00Z', detail_json: {actor_source: 'internal', enterprise_id: 'local'}};
  let role = 'superadmin';
  let projected = false;
  serve(request => {
    const path = new URL(request.url).pathname;
    if (path.endsWith('/auth/me')) return Response.json({csrf_token: 'local-csrf', role});
    if (path.endsWith('/accounts')) return Response.json({items: [], total: 0});
    if (path.endsWith('/audit/8/call')) return projected ? Response.json({call_id: 'call-06',
      request_id: 'local-request', model_id: 'fixture/chat', employee_id: 'fixture-employee', department_id: 'fixture-dept',
      status: 'completed', dispatched: true, usage_status: 'confirmed', total_tokens: 19, queue_wait_ms: 17,
      started_at: record.created_at}) : Response.json({}, {status: 404});
    if (path.endsWith('/audit/8')) return Response.json(record);
    if (path.endsWith('/audit')) return Response.json({items: [record], total: 1, through: 8});
    return Response.json({}, {status: 404});
  });
  await load('/#/settings');
  await click('平台审计');
  await text('local-operator');
  await click('查看详情');
  await text('local-request');
  assert.ok(requests.includes('GET /api/admin/audit/8'));
  record.category = 'model'; record.action = 'model_call'; record.detail_json.request_id = record.request_id;
  await load('/?model#/settings/audit');
  await click('查看详情');
  await click('查看 AI 调用记录');
  await text('暂无关联的在线调用记录');
  projected = true;
  await click('重试');
  await text('call-06');
  await text('17 ms');
  assert.ok(requests.includes('GET /api/admin/audit/8/call'));
  role = 'admin';
  const before = requests.length;
  await load('/?ordinary#/settings/audit');
  await text('无权限访问');
  assert.equal(requests.slice(before).some(request => request.includes('/api/admin/audit')), false);
  console.log('PASS: superadmin opens audit from system settings and reads scoped detail.');
};
