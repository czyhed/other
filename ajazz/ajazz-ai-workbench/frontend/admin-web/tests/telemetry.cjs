const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');

module.exports = async ({win, origin, js, text, wait, click, serve, requests, blocked}) => {
  const read = '2026-12-11T08:15:26Z';
  const base = {state:'available', scope:'dedicated', read_at:read};
  const metrics = {calls:12, errors:0, input_tokens:null, output_tokens:480};
  const window = {from:'2026-12-10T16:00:00Z', to:read, timezone:'UTC'};
  const coverage = {source:'ajazz_usage_projection', status:'unavailable', collecting_since:null, projected_through:null, has_gaps:true};
  const sample = {page:1, page_size:3, total:0, items:[], window, coverage};
  let mode = 'available', gateway = 'available', release, delayed = false;
  const periods = [];
  serve(async req => {
    assert.equal(req.method, 'GET');
    const {pathname, searchParams} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {csrf_token:'test-session', role:'admin'});
    if (pathname === '/api/admin/usage' || pathname === '/api/admin/calls') return json(200, sample);
    if (pathname === '/api/admin/usage/trend') return json(200, {window, coverage, bucket:'day', points:[], totals:{
      dispatched_calls:null, successful_calls:null, confirmed_tokens:null, pending_usage_calls:null,
    }});
    if (pathname === '/api/admin/overview') {
      const period = searchParams.get('period');
      periods.push(period);
      if (delayed) { delayed = false; return new Promise(resolve => { release = resolve; }); }
      if (mode === 'error') return json(500, {detail:'raw-private-value'});
      if (mode === '401') return json(401, {});
      const today = period === 'today';
      const series = today ? [
        ['15:00:00', 0], ['16:00:00', 0.00004], ['17:00:00', 0],
      ].map(([hour, cost_usd]) => ({time:`2026-12-11T${hour}+08:00`, calls:1, input_tokens:null, output_tokens:0, cost_usd})) : [
        ['07', 0], ['08', null], ['09', 0.125], ['10', 0.375],
      ].map(([day, cost_usd]) => ({time:`2026-12-${day}T00:00:00+08:00`, calls:1, input_tokens:null, output_tokens:0, cost_usd}));
      return json(200, {...base, metrics, period, quality:today ? {success_percent:0} : null,
        pricing:today ? {currency:'USD', cost_usd:0.00004, unpriced_calls:2} : null,
        series, since:series[0].time, bucket:today ? 'hour' : 'day', scope:mode === 'unverified' ? mode : 'dedicated'});
    }
    assert.equal(pathname, '/api/admin/gateway/channels');
    if (gateway === '403') return json(403, {});
    if (gateway === '401') return json(401, {});
    return json(200, {...base, state:gateway === 'empty' ? 'available' : gateway, channels:gateway === 'empty' ? [] : [
      {id:'channel-A', models:['model-a', 'model-b'], settings:'raw-private-value'}, {id:'channel-B', models:[]},
    ], reason:'raw-private-value'});
  });
  const list = selector => js(`[...document.querySelectorAll(${JSON.stringify(selector)})].map(node => node.textContent)`);
  const go = hash => win.loadURL(origin + '/' + hash);
  await go('#/overview');
  await text('部门消耗 Top 3');
  assert.deepEqual(periods, ['7d']);
  assert.deepEqual(await list('.workspace-metrics dt'), ['总请求数', '总消耗', '请求成功率', '活跃部门']);
  assert.deepEqual(await list('.workspace-metrics dd:first-of-type'), ['12', '暂无数据', '暂无数据', '未知']);
  assert.equal(await js(`document.querySelectorAll('main select').length`), 0);
  assert.equal(await js(`document.querySelectorAll('main figure').length`), 1);
  assert.equal(await js(`document.querySelector('figure .bucket-missing').textContent`), '×');
  assert.equal(await js(`(document.querySelector('figure .bucket-stroke').getAttribute('d').match(/M/g) || []).length`), 2);
  await click('数据表'); await text('2026-12-07 00:00 UTC+08:00');
  assert.deepEqual(await list('figure tbody td'), ['$0.00', '暂无数据', '$0.125', '$0.375']);
  console.log('PASS: overview has one area chart, exact source offsets, no person filters, and separate measured zero and missing buckets.');

  delayed = true;
  await click('今天');
  for (let n = 0; !release && n < 100; n++) await delay(10);
  assert.ok(release);
  await click('近 30 天');
  await text('需要关注');
  release(json(401, {}));
  await click('今天');
  await text('2 次调用未计价');
  assert.deepEqual(await list('.workspace-metrics dd:first-of-type'), ['12', '$0.00004', '0%', '未知']);
  await click('数据表'); await text('未到时段');
  assert.deepEqual(await list('figure tbody td'), ['$0.00', '$0.00004', '未到时段']);
  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  assert.ok(await js('document.documentElement.scrollWidth === document.documentElement.clientWidth'));
  await cdp.sendCommand('Emulation.setFocusEmulationEnabled', {enabled:true});
  await js(`document.querySelectorAll('figure [tabindex="0"]')[1].focus()`);
  await wait(`document.querySelector('figure [role=tooltip]')?.textContent.includes('$0.00004')`, 'Keyboard focus shows the exact amount');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  cdp.detach();
  console.log('PASS: fractional USD, pricing coverage, late session response, safe future slots, keyboard tooltip and mobile width.');

  mode = 'unverified'; await go('#/overview'); await text('Magpie 指标暂不可用');
  assert.equal(await js(`document.querySelector('.workspace-metrics dd').textContent`), '未知');
  mode = 'error'; await click('重试'); await text('无法读取运行指标');
  assert.equal(await js(`document.body.textContent.includes('raw-private-value')`), false);
  mode = '401'; await click('重试'); await text('管理会话已过期');
  assert.equal(await js(`Boolean(document.querySelector('main figure'))`), false);
  console.log('PASS: shared/unverified or failed gateways promptly fall back to the ledger without disclosing raw errors.');

  await win.loadURL(`${origin}/?scenario=gateway#/gateway`); await text('脱敏规则');
  assert.deepEqual(await list('[aria-label="网关治理视图"] button'), ['数据脱敏', '上游路由', '限流与重试', '治理记录']);
  await click('测试脱敏与拦截'); await text('此功能尚未连接管理 API'); await click('关闭');
  await click('上游路由'); await text('channel-A');
  assert.deepEqual(await list('table[aria-label="上游渠道列表"] tbody th'), ['channel-Amodel-a、model-b','channel-B未列出模型']);
  await text('未列出模型');
  assert.equal(await js(`document.body.textContent.includes('raw-private-value')`), false);
  gateway = 'partial'; await click('刷新'); await text('部分可用'); await text('model-b');
  gateway = 'empty'; await click('刷新'); await text('暂无固定渠道');
  gateway = 'unavailable'; await click('刷新'); await text('暂不可用'); assert.equal(await js(`Boolean(document.querySelector('main table'))`), false);
  gateway = '403'; await click('刷新'); await text('无权限访问');
  gateway = '401'; await click('刷新'); await text('管理会话已过期');
  assert.ok(requests.every(req => req.startsWith('GET /api/admin/')));
  assert.deepEqual(blocked, []);
  console.log('PASS: gateway remains read-only, with partial, empty, unavailable, forbidden and expired states.');
};
