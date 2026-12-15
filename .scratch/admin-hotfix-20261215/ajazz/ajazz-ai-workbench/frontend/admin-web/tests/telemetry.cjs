const assert = require('node:assert/strict');
const {json, delay} = require('./run.cjs');

module.exports = async ({win, origin, js, text, wait, click, serve, requests, blocked}) => {
  const read = '2026-12-11T08:15:26Z';
  const base = {state:'available', scope:'dedicated', read_at:read};
  const metrics = {calls:12, errors:0, input_tokens:200, output_tokens:480};
  let display_cny;
  const unknownQuality = {success_percent:null, mean_ttft_ms:null, timed_calls:null};
  const unknownPricing = {currency:'USD', cost_usd:null, unpriced_calls:null};
  const window = {from:'2026-12-10T16:00:00Z', to:read, timezone:'UTC'};
  const coverage = {source:'ajazz_usage_projection', status:'unavailable', collecting_since:null, projected_through:null, has_gaps:true};
  const sample = {page:1, page_size:3, total:0, items:[], window, coverage};
  let mode = 'available', gateway = 'available', release, delayed = false, tokenMode = 'known';
  const periods = [], ledgerQueries = [];
  const dayMs = 86_400_000;
  const ledgerDates = (daysBack) => new Date(Date.now() - daysBack * dayMs).toISOString().slice(0, 10);
  const from = `${ledgerDates(4)}T00:00:00.000Z`, to = `${ledgerDates(1)}T00:00:00.000Z`;
  const model = (id, calls) => ({id, calls, input_tokens:200, output_tokens:null, cost_usd:null, unpriced_calls:null});
  const models = [model('fixture-unknown', null), model('fixture-zero', 0), model('fixture-small', 2), {
    ...model('fixture-primary', 5), name:'raw-private-value', provider:'raw-private-channel',
  }];
  serve(async req => {
    assert.equal(req.method, 'GET');
    const {pathname, searchParams} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {csrf_token:'test-session', role:'admin'});
    if (['/api/admin/usage', '/api/admin/calls', '/api/admin/usage/trend'].includes(pathname)) {
      ledgerQueries.push([pathname, Object.fromEntries(searchParams)]);
      if (mode === 'ledger-denied') return json(403, {detail:'raw-private-value'});
      if (pathname !== '/api/admin/usage/trend') return json(200, sample);
      if (searchParams.get('from') === from && searchParams.get('to') === to) return json(200, {
        window:{from, to, timezone:'UTC'}, coverage:{...coverage, status:'partial'}, bucket:'day',
        points:[{time:from, input_tokens:2, output_tokens:3, dispatched_calls:1},
          {time:`${ledgerDates(3)}T00:00:00.000Z`, input_tokens:null, output_tokens:null, dispatched_calls:1}],
        totals:{dispatched_calls:2, successful_calls:1, confirmed_tokens:5, pending_usage_calls:1},
      });
      return json(200, {window, coverage, bucket:'day', points:[], totals:{
        dispatched_calls:null, successful_calls:null, confirmed_tokens:null, pending_usage_calls:null,
      }});
    }
    if (pathname === '/api/admin/overview') {
      const period = searchParams.get('period');
      periods.push(period);
      if (delayed) { delayed = false; return new Promise(resolve => { release = resolve; }); }
      if (mode === 'error') return json(500, {detail:'raw-private-value'});
      if (mode === '403') return json(403, {detail:'raw-private-value'});
      if (mode === '401') return json(401, {});
      if (mode === 'upstream_timeout' || mode === 'stale_window') return json(200, {
        state:'unavailable', scope:'dedicated', read_at:null, reason:mode, period, bucket:null, since:null,
        metrics:{calls:null, errors:null, input_tokens:null, output_tokens:null}, quality:unknownQuality,
        pricing:unknownPricing, series:[], models:[],
      });
      // The serialized presets start at source-local midnight and include 24/7/30 buckets.
      const today = period === 'today', size = {today:24, '7d':7, '30d':30}[period];
      assert.ok(size);
      const series = Array.from({length:size}, (_, i) => {
        const day = new Date(Date.UTC(2026, 11, 11 - (today ? 0 : size - i - 1))).toISOString().slice(0, 10);
        const hour = String(today ? i : 0).padStart(2, '0');
        const calls = today ? (i === 16 ? 12 : 0) : !today && mode === 'partial' && i === 1 ? null : [0, 0, 3, 9][i] ?? 0;
        return {time:`${day}T${hour}:00:00+08:00`, calls,
          input_tokens:0, output_tokens:0, cost_usd:today ? (i === 16 ? 0.00004 : 0) : i < 4 ? [0, null, 0.125, 0.375][i] : 0,
          unpriced_calls:today ? (i === 16 ? 2 : 0) : null};
      });
      const {time:since} = series[0];
      return json(200, {...base, state:mode === 'partial' ? 'partial' : 'available', reason:mode === 'partial' ? 'incomplete_data' : null,
        read_at:mode === 'malformed' ? 'raw-private-value' : read,
        metrics:{...metrics, ...(today ? {errors:12} : {}), ...(tokenMode === 'partial' ? {input_tokens:0, output_tokens:null} : tokenMode === 'zero' ? {input_tokens:0, output_tokens:0} : {})}, period, quality:{...unknownQuality, success_percent:today ? 0 : null},
        display_cny, pricing:today ? {currency:'USD', cost_usd:0.00004, unpriced_calls:2}
          : period === '30d' ? {currency:'USD', cost_usd:0.5, unpriced_calls:0} : unknownPricing,
        series, since, bucket:today ? 'hour' : 'day', scope:mode === 'unverified' ? mode : 'dedicated',
        ...(today ? {} : {models:period === '30d' ? [] : models}),
        model_usage:[model('raw-private-model', 1000)],
      });
    }
    if (pathname === '/api/admin/gateway/policy' || pathname.startsWith('/api/admin/gateway/masking/')) {
      return json(503, {detail:'raw-private-value'});
    }
    assert.equal(pathname, '/api/admin/gateway/channels');
    if (gateway === '403') return json(403, {});
    if (gateway === '401') return json(401, {});
    if (gateway === 'error') return json(500, {detail:'raw-private-value'});
    if (gateway === 'unavailable') return json(200, {
      state:'unavailable', scope:'dedicated', read_at:null, reason:'mapping_unavailable', channels:[],
    });
    return json(200, {...base, state:gateway === 'empty' ? 'available' : gateway, channels:gateway === 'empty' ? [] : [
      {id:'channel-A', models:['stub/gpt-6.1-sol', 'model-b'], settings:'raw-private-value'}, {id:'channel-B', models:[]},
    ], reason:'raw-private-value'});
  });
  const list = selector => js(`[...document.querySelectorAll(${JSON.stringify(selector)})].map(node => node.textContent)`);
  const mainText = () => js(`document.querySelector('main').innerText`);
  const assertOverviewReadTime = async () => {
    await text('读取时间');
    assert.deepEqual(await list(`main time[datetime="${read}"]`), ['2026-12-11 08:15:26 UTC']);
  };
  await win.loadURL(`${origin}/#/overview`);
  await text('部门消耗 Top 3');
  assert.equal(await js(`document.querySelector('[aria-label="时间范围"] [aria-pressed="true"]').textContent`), '今天');
  await wait(`!document.querySelector('[aria-label="部门消耗 Top 3"]').innerText.includes('正在读取')`, 'Department read settled');
  assert.match(await mainText(), /采集覆盖不可用/);
  assert.doesNotMatch(await mainText(), /暂无可排名|0 次失败请求/);
  assert.deepEqual(periods, ['today']);
  periods.length = 0;
  await click('近 7 天'); await text('部门消耗 Top 3');
  await assertOverviewReadTime();
  assert.doesNotMatch(await mainText(), /网关指标覆盖不完整/);
  assert.match(await mainText(), /未计价调用数未知/);
  assert.deepEqual(periods, ['7d']);
  assert.match(await mainText(), /错误或取消统计不完整/);
  assert.deepEqual(await list('[aria-label="Magpie Token 用量"] span'), ['输入 Token　200', '输出 Token　480']);
  assert.deepEqual(await list('.workspace-metrics dt'), ['总请求数', '总 Token', '总消耗', '请求成功率', '活跃部门']);
  assert.deepEqual(await list('.workspace-metrics dd:first-of-type'), ['12', '680', '暂无数据', '暂无数据', '未知']);
  assert.equal(await js(`document.querySelectorAll('main select').length`), 0);
  const consumption = '[aria-label="全平台消耗趋势"]';
  const analysis = '[aria-label="模型调用分析"]';
  const within = async (selector, label) => {
    const button = `[...document.querySelectorAll(${JSON.stringify(`${selector} button`)})].find(node => node.textContent.trim() === ${JSON.stringify(label)})`;
    await wait(`${button} !== undefined`, `Missing chart action: ${label}`);
    await js(`${button}.click()`);
  };
  assert.equal(await js(`document.querySelectorAll('${consumption} figure').length`), 1);
  assert.deepEqual(await list(`${consumption} .bucket-missing`), ['×']);
  const segments = () => js(`document.querySelector('${consumption} .bucket-stroke')?.getAttribute('d').match(/M/g)?.length`);
  assert.equal(await segments(), 2);
  const chartHeight = await js(`document.querySelector('${consumption}').getBoundingClientRect().height`);
  await within(consumption, '数据表'); await text('2026-12-05 00:00 UTC+08:00');
  assert.equal(await js(`!!document.querySelector('${consumption} dialog:modal')`), true, 'Data tables must open as a modal');
  assert.equal(await js(`document.querySelector('${consumption}').getBoundingClientRect().height`), chartHeight,
    'Opening data must not expand the chart panel');
  const weeklyCosts = ['$0.00', '暂无数据', '$0.125', '$0.375', '$0.00', '$0.00', '$0.00'];
  assert.deepEqual(await list(`${consumption} tbody td`), weeklyCosts);
  await within(consumption, '关闭');
  assert.equal(await js(`!!document.querySelector('dialog:modal')`), false);
  assert.deepEqual(await list('[aria-label="消耗分布图类型"] button'), ['柱状图', '面积图', '折线图']);
  await within(consumption, '柱状图');
  await wait(`Boolean(document.querySelector('${consumption} .bucket-plot-bar'))`, 'Consumption can render as bars');
  assert.equal((await list(`${consumption} .bucket-bar`)).length, 2);
  assert.equal((await list(`${consumption} .bucket-zero`)).length, 4);
  assert.deepEqual(await list(`${consumption} .bucket-missing`), ['×']);
  assert.deepEqual(await list(`${consumption} tbody td`), weeklyCosts);
  assert.ok(await js(`document.querySelector('${consumption} .bucket-bar').getBoundingClientRect().width > 0`));
  await within(consumption, '折线图');
  await wait(`Boolean(document.querySelector('${consumption} .bucket-plot-line'))`, 'Consumption can render as a line');
  assert.deepEqual(await list(`${consumption} .bucket-area`), []);
  assert.equal(await segments(), 2);
  await within(consumption, '面积图');
  await wait(`Boolean(document.querySelector('${consumption} .bucket-plot-area .bucket-area'))`, 'Consumption can return to area');
  assert.equal(periods.length, 1, 'Changing chart form does not change the query window');
  console.log('PASS: consumption switches bar/area/line without refetch, preserving source offsets, real zero and missing buckets.');

  assert.deepEqual(await list(`${analysis} [role="group"] button`), ['整体趋势', '调用次数分布', '调用次数排行']);
  await within(analysis, '数据表');
  assert.deepEqual(await list(`${analysis} tbody td`), ['0', '0', '3', '9', '0', '0', '0']);
  await within(analysis, '关闭');
  await within(analysis, '调用次数分布');
  assert.deepEqual(await list(`${analysis} li strong`), ['fixture-primary', 'fixture-small', 'fixture-zero', 'fixture-unknown']);
  assert.deepEqual(await list(`${analysis} li .overview-model-count`), ['5', '2', '0', '未知']);
  assert.deepEqual(await js(`[...document.querySelectorAll('${analysis} li')].map(row => row.querySelector('.overview-model-bar')?.style.width ?? null)`),
    ['100%', '40%', '0%', null]);
  await within(analysis, '调用次数排行');
  assert.deepEqual(await list(`${analysis} tbody th`), ['fixture-primary', 'fixture-small', 'fixture-zero', 'fixture-unknown']);
  assert.deepEqual(await list(`${analysis} tbody td`), ['5', '2', '0', '未知']);
  assert.doesNotMatch(await mainText(), /raw-private/);
  assert.deepEqual(periods, ['7d']);
  console.log('PASS: model trend uses overall series and model distribution/ranking use public aggregate IDs and counts, with true zero and unknown distinct.');

  delayed = true;
  await click('今天');
  for (let n = 0; !release && n < 100; n++) await delay(10);
  assert.ok(release);
  await click('近 30 天');
  await text('需要关注');
  assert.match(await mainText(), /0 次调用未计价/);
  assert.doesNotMatch(await mainText(), /未计价调用数未知|费用仅包含已计价部分/);
  for (const chart of [consumption, analysis]) {
    await within(chart, '数据表');
    assert.equal((await list(`${chart} tbody td`)).length, 30);
    assert.equal((await list(`${chart} tbody th`))[0], '2026-11-12 00:00 UTC+08:00');
    assert.ok(await js(`(() => {
      const modal = document.querySelector('dialog:modal');
      const last = modal.querySelector('tbody tr:last-child');
      last.scrollIntoView({block:'end'});
      const reachable = node => {
        const r = node.getBoundingClientRect();
        return node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
      };
      return reachable(last) && reachable(modal.querySelector('button'));
    })()`), `${chart} keeps Close clickable at the last day`);
    await within(chart, '关闭');
    assert.equal(await js(`!!document.querySelector('dialog:modal')`), false);
  }
  await within(analysis, '调用次数分布');
  await text('未提供模型聚合');
  assert.doesNotMatch(await mainText(), /fixture-primary/);
  release(json(401, {}));
  await click('今天');
  await text('2 次调用未计价');
  await within(analysis, '调用次数排行');
  await text('未提供模型聚合');
  assert.deepEqual(await list('.workspace-metrics dd:first-of-type'), ['12', '680', '$0.00004', '0%', '未知']);
  await within(consumption, '数据表'); await text('未到时段');
  const todayCosts = await list(`${consumption} tbody td`);
  assert.equal(todayCosts.length, 24);
  assert.deepEqual(todayCosts.slice(15, 18), ['$0.00', '$0.00004', '未到时段']);
  await within(consumption, '关闭');
  assert.deepEqual(periods, ['7d', 'today', '30d', 'today']);
  const cdp = win.webContents.debugger;
  const noHorizontalScroll = async () => {
    const [viewport, client, scroll] = await js('[innerWidth, document.documentElement.clientWidth, document.documentElement.scrollWidth]');
    assert.equal(viewport, 390);
    assert.equal(scroll, client, 'Page does not overflow horizontally');
  };
  const key = async (value, code, virtualKey) => {
    const input = {key:value, code, windowsVirtualKeyCode:virtualKey};
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyDown', ...input, text:value === 'Enter' ? '\r' : value});
    await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyUp', ...input});
  };
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  await cdp.sendCommand('Emulation.setFocusEmulationEnabled', {enabled:true});
  await js(`document.querySelector('[aria-label="消耗分布图类型"] button:last-child').focus()`);
  await key('Enter', 'Enter', 13);
  await wait(`Boolean(document.querySelector('${consumption} .bucket-plot-line'))`, 'Keyboard activates line view');
  await noHorizontalScroll();
  await js(`document.querySelectorAll('${consumption} figure [tabindex="0"]')[16].focus()`);
  await wait(`document.querySelector('${consumption} figure [role=tooltip]')?.textContent.includes('$0.00004')`, 'Keyboard focus shows the exact amount');
  console.log('PASS: preset queries, fractional USD, pricing coverage, late session response, future slots and keyboard/mobility.');

  mode = 'partial'; tokenMode = 'partial'; await click('近 7 天');
  await text('部分可用 · 网关指标覆盖不完整');
  assert.deepEqual(await list('[aria-label="Magpie Token 用量"] span'), ['输入 Token　0', '输出 Token　未知']);
  await assertOverviewReadTime();
  assert.deepEqual(await list('.workspace-metrics dd:first-of-type'), ['12', '未知', '暂无数据', '暂无数据', '未知']);
  await within(analysis, '数据表');
  assert.deepEqual(await list(`${analysis} tbody td`), ['0', '未知', '3', '9', '0', '0', '0']);
  assert.ok(await js(`(() => {const r = document.querySelector('dialog:modal').getBoundingClientRect();
    return r.left >= 16 && r.right <= document.documentElement.clientWidth - 16 && r.top >= 0 && r.bottom <= innerHeight;})()`));
  await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
  await cdp.sendCommand('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
  await wait('!document.querySelector("dialog:modal")', 'Escape closes the floating data table');
  await js(`document.querySelector('[aria-label="模型调用分析视图"] button:nth-child(2)').focus()`);
  await key(' ', 'Space', 32);
  await text('fixture-primary');
  await noHorizontalScroll();
  assert.ok(await js(`document.querySelector('${analysis} .overview-model-bar').getBoundingClientRect().width > 0`));
  await js(`document.querySelector('${analysis} li').focus()`);
  await wait(`document.querySelector('${analysis} [role="tooltip"]')?.textContent === 'fixture-primary · 5 次调用'`,
    'Keyboard focus shows model count tooltip');
  assert.ok(await js(`[...document.querySelectorAll('${consumption} .workspace-tick')].filter(node => node.getBoundingClientRect().width).every(node => node.getBoundingClientRect().height < 24)`),
    'Narrow chart dates remain on one line');
  await within(analysis, '调用次数排行');
  await noHorizontalScroll();
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  cdp.detach();
  console.log('PASS: partial coverage, read timestamp, unknown trend bucket and keyboard model switch fit at 390px.');

  tokenMode = 'zero'; mode = 'available'; await click('近 30 天'); await text('Magpie 网关');
  assert.deepEqual(await list('[aria-label="Magpie Token 用量"] span'), ['输入 Token　0', '输出 Token　0']);
  assert.equal((await list('.workspace-metrics dd:first-of-type'))[1], '0');
  tokenMode = 'known';
  display_cny = {rate:7.25, stale:false};
  await click('刷新概览'); await text('估算费用（CNY）');
  assert.equal((await list('.workspace-metrics dd:first-of-type'))[2], '¥3.625');
  await within(consumption, '数据表');
  assert.deepEqual((await list(`${consumption} tbody td`)).slice(0, 4), ['¥0.00', '暂无数据', '¥0.90625', '¥2.71875']);
  await within(consumption, '关闭');
  display_cny = {rate:null, stale:false};
  await click('刷新概览'); await text('汇率不可用');
  assert.equal((await list('.workspace-metrics dd:first-of-type'))[2], '$0.50');
  display_cny = undefined;
  console.log('PASS: gateway Token totals distinguish measured zero from incomplete input/output receipts.');

  const periodButtons = '[aria-label="时间范围"] button';
  assert.deepEqual(await list(periodButtons), ['今天', '近 7 天', '近 30 天', '自选日期']);
  const requestCount = periods.length;
  const queryCount = ledgerQueries.length;
  const dates = async (first, last) => {
    await js(`document.querySelector('[name="dateFrom"]').value = ${JSON.stringify(first)}`);
    await js(`document.querySelector('[name="dateThrough"]').value = ${JSON.stringify(last)}`);
    await click('应用日期');
  };
  const filterLayout = () => js(`(() => {
    const nodes = document.querySelectorAll('.workspace-filters, [aria-label="时间范围"] button, .workspace-metrics');
    return [...nodes].map(node => { const {top, left, width, height} = node.getBoundingClientRect(); return [top, left, width, height]; });
  })()`);
  const beforeDates = await filterLayout();
  await click('自选日期');
  assert.deepEqual(await filterLayout(), beforeDates, 'Custom dates must open without shifting the filter row or metrics');
  assert.ok(await js(`document.querySelector('.workspace-dates').getBoundingClientRect().top >=
    document.querySelector('[aria-label="时间范围"]').getBoundingClientRect().bottom`), 'The date panel opens below the controls');
  await dates(ledgerDates(31), ledgerDates(2));
  await text('请选择最近 30 天内有效的起止日期');
  assert.equal(ledgerQueries.length, queryCount);
  await dates(ledgerDates(4), ledgerDates(2));
  await text('Magpie 不提供自选日期的费用统计。');
  await within(consumption, '数据表');
  assert.deepEqual(await list(`${consumption} tbody td`), ['5', '暂无数据']);
  await within(consumption, '关闭');
  assert.doesNotMatch(await mainText(), /USD|fixture-primary|读取时间/);
  assert.deepEqual(await list('[aria-label="Magpie Token 用量"]'), []);
  assert.deepEqual((await list('.workspace-metrics dd:first-of-type')).slice(1, 3), ['5', '暂无数据']);
  const customQueries = ledgerQueries.slice(queryCount);
  assert.deepEqual(customQueries.map(([path]) => path).sort(), ['/api/admin/calls', '/api/admin/usage', '/api/admin/usage/trend']);
  for (const [, params] of customQueries) assert.deepEqual({from:params.from, to:params.to}, {from, to});
  assert.equal(periods.length, requestCount);
  mode = 'available'; await click('近 7 天'); await text('Magpie 网关');
  console.log('PASS: custom dates use only the previous 30 days of the ledger, with no gateway spend or model aggregates.');

  for (const failure of ['error', 'upstream_timeout', 'stale_window', 'unverified', 'malformed']) {
    await click('近 7 天'); await text('Magpie 网关');
    await within(analysis, '调用次数排行'); await text('fixture-primary');
    mode = failure;
    await click('近 30 天');
    await text('Magpie 指标暂不可用');
    await text('暂无分时数据');
    assert.equal((await list('.workspace-metrics dd:first-of-type'))[0], '未知');
    const fallback = await mainText();
    assert.match(fallback, /AJAZZ 已采集派发/);
    assert.doesNotMatch(fallback, /Magpie 网关|读取时间|网关指标覆盖不完整|raw-private-value|fixture-primary|估算费用（USD）/);
    assert.equal(await js(`document.querySelectorAll('main figure, ${analysis}').length`), 0);
    mode = 'available';
    await click('重试'); await text('Magpie 网关');
  }
  await click('自选日期');
  mode = 'ledger-denied';
  await dates(ledgerDates(4), ledgerDates(2));
  await text('Magpie 不提供自选日期的费用统计。');
  await wait(`!document.querySelector('[aria-label="部门消耗 Top 3"]').innerText.includes('正在读取')`, 'Denied department read settled');
  assert.match(await js(`document.querySelector('[aria-label="部门消耗 Top 3"]').innerText`), /无权限/);
  await wait(`document.querySelector('[aria-label="需要关注"]').innerText.includes('无权限') && !!document.querySelector('main .data-state-forbidden')`,
    'Denied failed calls and trend must show permission errors');
  assert.doesNotMatch(await mainText(), /raw-private|查日志|暂无可排名|暂无分时数据/);
  mode = '403'; await click('近 7 天');
  await wait(`!document.querySelector('[aria-label="部门消耗 Top 3"]') &&
    !!document.querySelector('main .data-state:not(.data-state-loading)')`, 'Overview access response arrived');
  assert.match(await mainText(), /无权限访问/);
  assert.doesNotMatch(await mainText(), /重试|暂不可用|raw-private|读取时间|Magpie 网关/);
  mode = 'available';
  await click('网关治理'); await text('脱敏观测暂不可用');
  const beforeReturn = periods.length;
  await click('平台概览');
  await wait(`!!document.querySelector('main time, main .data-state:not(.data-state-loading)')`, 'Overview returned');
  assert.deepEqual(periods.slice(beforeReturn), ['7d'], 'Returning after denial must retry the original preset');
  await assertOverviewReadTime();
  mode = '401'; await click('今天'); await text('管理会话已过期');
  assert.equal(await js(`Boolean(document.querySelector('main figure'))`), false);
  console.log('PASS: overview HTTP errors, timeout, stale or malformed readings and unverified scope clear gateway data and show the labeled ledger fallback.');

  await win.loadURL(`${origin}/?scenario=gateway#/gateway`); await text('脱敏观测暂不可用');
  assert.deepEqual(await list('[aria-label="网关治理视图"] button'), ['脱敏观测', '数据脱敏', '上游路由', '限流与重试', '治理记录']);
  await click('数据脱敏'); await text('网关策略暂不可用');
  assert.doesNotMatch(await mainText(), /保存脱敏规则|raw-private-value/);
  await click('上游路由'); await text('channel-A');
  assert.deepEqual(await list('table[aria-label="上游渠道列表"] tbody th'), ['channel-A', 'channel-B']);
  assert.deepEqual(await list('table[aria-label="上游渠道列表"] tbody td'), ['gpt-6.1-sol、model-b', '未列出模型']);
  assert.deepEqual(await list('[aria-label="固定渠道清单"] button'), ['刷新'], 'Fixed channel mappings are read-only');
  await text('未列出模型');
  assert.equal(await js(`document.body.textContent.includes('raw-private-value')`), false);
  gateway = 'partial'; await click('刷新'); await text('部分可用'); await text('model-b');
  gateway = 'unavailable'; await click('刷新'); await text('本次读取未取得可展示的固定渠道清单');
  assert.deepEqual(await list('table[aria-label="上游渠道列表"]'), []);
  assert.doesNotMatch(await mainText(), /channel-A|model-b|暂无固定渠道|mapping_unavailable/);
  gateway = 'available'; await click('刷新'); await text('channel-A');
  gateway = 'error'; await click('刷新'); await text('读取失败');
  assert.deepEqual(await list('table[aria-label="上游渠道列表"]'), []);
  assert.doesNotMatch(await mainText(), /channel-A|model-b|raw-private-value/);
  gateway = 'empty'; await click('刷新'); await text('暂无固定渠道');
  gateway = '403'; await click('刷新'); await text('无权限访问');
  gateway = '401'; await click('刷新'); await text('管理会话已过期');
  assert.ok(requests.every(req => req.startsWith('GET /api/admin/')));
  assert.deepEqual(blocked, []);
  console.log('PASS: missing mappings and HTTP 500 clear old channels; read-only, partial, empty, forbidden and expired states are preserved.');
  await maskingSettings({win, origin, js, text, wait, click, serve, mainText, list});
  await governance({win, origin, js, text, wait, click, serve, mainText, list});
  await masking({win, origin, js, text, wait, click, serve, mainText, list});
  await require('./masking-comparison.cjs')({win, origin, js, text, wait, click, serve});
};

async function maskingSettings({win, origin, js, text, wait, click, serve, mainText, list}) {
  const path = '/api/admin/gateway/masking/settings', csrf = 'fixture-settings';
  let role = 'admin', reads = 0, failure, release, finishSwitch;
  const writes = [];
  let settings = {revision:'r1', words:[], any_case:false, whole:true, enabled:false, rules:[]};
  serve(async req => {
    const {pathname} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {role, csrf_token:csrf});
    if (pathname !== path) return json(503, {});
    assert.equal(req.url, origin + path);
    if (req.method === 'GET') {
      reads++;
      return json(200, failure === 'malformed' ? {...settings, revision:null} : settings);
    }
    assert.equal(req.method, 'PUT');
    assert.equal(req.headers.get('Origin'), origin);
    assert.equal(req.headers.get('X-CSRF-Token'), csrf);
    const body = await req.json();
    writes.push(body);
    const {expected_revision, ...change} = body;
    assert.equal(expected_revision, settings.revision);
    if (failure === 'hold') return new Promise(resolve => { release = resolve; });
    if (failure === 409) settings = {...settings, revision:'fresh', words:['回读样本']};
    if (failure) return json(failure, {detail:'raw-private-value'});
    settings = {...settings, ...change, revision:`r${writes.length + 1}`};
    if (finishSwitch) await new Promise(resolve => { finishSwitch = resolve; });
    return json(200, settings);
  });
  win.setContentSize(1450, 910);
  await win.loadURL(`${origin}/?words#/gateway`); await text('脱敏观测暂不可用');
  await click('数据脱敏'); await text('网关策略暂不可用');
  assert.doesNotMatch(await mainText(), /脱敏设置|自定义脱敏规则/);
  assert.equal(reads, 0, 'An ordinary administrator must not request private settings');
  role = 'superadmin';
  await win.loadURL(`${origin}/?rules#/gateway`); await text('脱敏观测暂不可用');
  assert.equal(reads, 0, 'Do not prefetch sensitive settings');
  await click('数据脱敏'); await text('网关策略暂不可用');
  await text('自定义脱敏规则');
  assert.equal(reads, 1, 'Superadmins can read Magpie settings independently of governance policy');
  const words = 'section[aria-label="脱敏词"]', rules = 'section[aria-label="自定义脱敏规则"]';
  const node = selector => `document.querySelector(${JSON.stringify(selector)})`;
  const press = async (section, label) => {
    const target = `Array.from(${node(section)}.querySelectorAll('button:enabled')).find(b => b.textContent === ${JSON.stringify(label)})`;
    await wait(`!!${target}`, `Missing enabled action: ${section} ${label}`);
    await js(`${target}.click()`);
  };
  const type = (selector, value) => js(`(() => {const input = ${node(selector)}; input.focus();
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value').set.call(input, ${JSON.stringify(value)});
    input.dispatchEvent(new Event('input', {bubbles:true}));})()`);
  const saved = async (revision, change) => {
    await wait(`${node(words)} && !${node(`${words} input`)}.matches(':disabled')`, 'Settings did not finish saving');
    assert.deepEqual(writes.at(-1), {expected_revision:revision, ...change});
  };
  const wordChange = (words, any_case = false, whole = true) => ({words, any_case, whole});
  await js(`Object.defineProperty(navigator, 'clipboard', {value:{writeText:async value => {window.copied = value;}}})`);
  assert.deepEqual(await list(`${words} button`), ['导入…','复制','显示','添加']);
  await press(words, '导入…');
  const masked = () => js(`[...document.querySelectorAll('${words} input, ${words} textarea')].map(i => getComputedStyle(i).webkitTextSecurity)`);
  assert.deepEqual(await masked(), ['disc', 'disc']);
  await type(`${words} textarea`, '示例，示例, 测试\n样本'); await text('新词：3'); await press(words, '导入');
  await wait(`!${node(`${words} textarea`)}`, 'Close import only after success');
  await saved('r1', wordChange(['示例','测试','样本']));
  assert.deepEqual(await masked(), ['disc','disc','disc','disc']);
  await press(words, '显示'); assert.deepEqual(await masked(), ['none','none','none','none']);
  await press(words, '复制'); assert.equal(await js('window.copied'), '示例\n测试\n样本');
  await press(words, '隐藏'); await type(`${words} input`, '修改');
  // A hidden BrowserWindow changes activeElement on blur without dispatching focusout.
  await js(`${node(`${words} input`)}.dispatchEvent(new FocusEvent('focusout', {bubbles:true}))`);
  await saved('r2', wordChange(['修改','测试','样本']));
  await press(words, '×'); await saved('r3', wordChange(['测试','样本']));
  await type(`${words} input[placeholder="人名、代号、主机名"]`, '新增'); await press(words, '添加');
  await saved('r4', wordChange(['测试','样本','新增']));
  const switchPanel = '[aria-label="Magpie 脱敏设置"]';
  const switchStyle = () => js(`(() => {
    const panel = ${node(switchPanel)};
    return {
      opacity: getComputedStyle(panel).opacity,
      positions: [...panel.querySelectorAll('.mp-switch button')].map(button => {
        const {x, y, width, height} = button.getBoundingClientRect();
        return [x, y, width, height];
      }),
    };
  })()`);
  async function toggle(label, choice, revision, change) {
    const selector = `[aria-label="${label}"]`;
    const pressed = `${node(`${selector} [aria-pressed=true]`)}.textContent`;
    const prior = await js(pressed);
    const style = await switchStyle();
    const count = writes.length;
    finishSwitch = () => {};
    await press(selector, choice);
    await wait(`${node(switchPanel)}.getAttribute('aria-busy') === 'true'`, 'Switch save must be pending');
    try {
      assert.deepEqual(await switchStyle(), style, 'Saving a switch must keep the whole editor at the same opacity and position');
      assert.equal(await js(pressed), prior, 'The selected state stays confirmed while the save is in flight');
    } finally {
      finishSwitch();
      finishSwitch = undefined;
    }
    await saved(revision, change);
    assert.equal(await js(pressed), choice);
    assert.deepEqual(await switchStyle(), style);
    await press(selector, choice);
    assert.equal(writes.length, count + 1, 'Clicking the selected state again must not save');
  }
  await toggle('脱敏词不区分大小写', '开启', 'r5', wordChange(['测试','样本','新增'], true));
  await toggle('仅完整单词匹配', '关闭', 'r6', wordChange(['测试','样本','新增'], true, false));
  await toggle('脱敏密钥', '开启', 'r7', {enabled:true});
  console.log('PASS: only superadmins load masking settings; hidden words, clipboard, edits and independent match flags use CSRF and readback revisions.');

  assert.deepEqual(await list(`${rules} button`), ['导入…','复制','前缀','正则','添加']);
  await press(rules, '导入…');
  assert.deepEqual(await list(`${rules} [aria-pressed=true]`), ['前缀','正则']);
  assert.deepEqual(await js(`(() => {const box = ${node(rules)}, name = box.querySelector('input');
    const submit = [...box.querySelectorAll('button')].find(b => b.textContent === '导入');
    return [name.offsetWidth, name.offsetHeight, box.querySelector('textarea').offsetHeight, getComputedStyle(submit).opacity];
  })()`), [110, 27, 104, '1'], 'The Magpie editor keeps compact inputs and a full-color import action');
  const prefix = {kind:'FIXTURE', prefix:'demo_'}, regex = {kind:'REF', regex:'REF=[0-9]{2,5}'};
  const addKind = `${rules} input[aria-label="规则名称"]`, match = `${rules} input[aria-label="匹配内容"]`;
  await type(addKind, prefix.kind); await type(match, prefix.prefix); await press(rules, '添加');
  await saved('r8', {rules:[prefix]});
  await type(`${rules} textarea`, 'REF=REF=[0-9]{2,5}\nREF\tREF=[0-9]{2,5}'); await text('新规则：1');
  await press(rules, '导入'); await saved('r9', {rules:[prefix, regex]});
  await press(rules, '复制'); assert.deepEqual(JSON.parse(await js('window.copied')), [prefix,regex]);
  await press(rules, '编辑'); await press('[aria-label="编辑规则"]', '正则');
  await type(`[aria-label="编辑规则"] input[aria-label="匹配内容"]`, 'demo_.+');
  await press(rules, '保存'); await saved('r10', {rules:[{kind:'FIXTURE', regex:'demo_.+'}, regex]});
  await press(rules, '移除'); await saved('r11', {rules:[regex]});
  await press(rules, '导入…'); await type(`${rules} textarea`, await js('window.copied')); await text('新规则：1');
  await press(rules, '导入'); await saved('r12', {rules:[regex, prefix]});
  await press(rules, '导入…'); await press('[aria-label="导入匹配方式"]', '前缀');
  await type(`${rules} textarea`, 'local_\n1234567890123456-extra=number_'); await text('CUSTOM');
  win.setContentSize(390, 780);
  await wait(`innerWidth <= 390 && document.documentElement.scrollWidth <= innerWidth`, 'Settings must fit a narrow screen');
  await press(rules, '导入'); await saved('r13', {rules:[regex, prefix, {kind:'CUSTOM', prefix:'local_'},
    {kind:'CUSTOM_1234567890123456', prefix:'number_'}]});
  console.log('PASS: prefix and regex add, edit, remove, line and JSON imports, preview, deduplication and copy work at desktop and phone widths.');

  failure = 422;
  await press(rules, '导入…'); await type(`${rules} textarea`, 'BAD=(abc'); await press(rules, '导入');
  await text('请核对'); assert.equal(await js(`${node(`${rules} textarea`)}.value`), 'BAD=(abc');
  failure = 409;
  const before = writes.length;
  await press(words, '×'); await text('脱敏设置已变更');
  await wait(`${node(`${words} input`)}?.value === '回读样本'`, 'Conflicts require a fresh read');
  assert.equal(writes.length, before + 1, 'A conflict must not replay the write');
  failure = 503; await press(words, '×'); await text('保存结果尚未确认');
  assert.equal(writes.at(-1).expected_revision, 'fresh');
  assert.doesNotMatch(await mainText(), /raw-private-value/);
  failure = 'malformed'; await click('重新读取脱敏设置'); await text('脱敏设置暂不可用');
  assert.equal(await js(`!!${node(words)}`), false, 'Missing revision must not expose writable settings');
  failure = 'hold'; await click('重新读取脱敏设置'); await text('自定义脱敏规则');
  await js(`window.fetch = ((fetch) => (url, options) => {
    if (String(url).endsWith('${path}') && options.method === 'PUT') options.signal.addEventListener('abort', () => window.saveAborted = true);
    return fetch(url, options);
  })(window.fetch); void 0`);
  await press(words, '×');
  for (let i = 0; !release && i < 100; i++) await delay(10);
  assert.ok(release);
  await click('限流与重试'); await wait('window.saveAborted', 'Leaving the tab must cancel a pending save');
  release(json(401, {})); failure = 401; await click('数据脱敏'); await text('自定义脱敏规则');
  await press(words, '×'); await text('管理会话已过期');
  console.log('PASS: invalid rules preserve drafts, conflicts reread without replay, unconfirmed writes fail closed and only active settings requests expire sessions.');
}

async function governance({win, origin, js, text, wait, click, serve, mainText, list}) {
  const redaction = {enabled:false, fields:['message','system','tool'], kinds:['email','phone','identity','bank_card','secret','ipv4'], replacement:'[REDACTED]'};
  const protection = {requests_per_minute:null, timeout_seconds:null, connect_retries:0};
  let policy = {revision:0, redaction, protection, glossary:null};
  const writes = [], events = [];
  const actor = '56ad014c-2b98-4e42-85ec-bba96f936754';
  let reads = 0, readError, role = 'admin', hold, release, stalePreview = false;
  serve(async req => {
    const {pathname, searchParams} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {role, csrf_token:'gateway-csrf'});
    if (pathname === '/api/admin/accounts' || pathname.startsWith('/api/admin/gateway/masking/')) return json(503, {});
    if (pathname === '/api/admin/gateway/governance-events') {
      assert.equal(req.method, 'GET');
      assert.equal(searchParams.get('limit'), '50');
      const offset = Number(searchParams.get('offset'));
      return json(200, {items:events.slice(offset, offset + 50)});
    }
    if (req.method === 'GET') {
      assert.equal(pathname, '/api/admin/gateway/policy');
      reads++;
      return readError ? json(readError, {detail:'raw-private-value'}) : json(200, policy);
    }
    assert.equal(req.headers.get('X-CSRF-Token'), 'gateway-csrf');
    assert.equal(req.headers.get('Origin'), origin);
    const body = await req.json();
    writes.push(body);
    if (hold) return new Promise(resolve => {release = resolve;});
    if (body.expected_revision !== policy.revision) return json(409, {detail:'raw-private-value'});
    const record = (action, outcome, hit_count) => events.unshift({action, outcome, hit_count, actor,
      revision:policy.revision, occurred_at:'2026-12-13T01:00:00Z'});
    if (pathname === '/api/admin/gateway/test') {
      assert.equal(req.method, 'POST');
      if (stalePreview) return json(200, {revision:1, disposition:'passed', hit_count:0, preview:'stale-private-value'});
      const blocked = policy.glossary?.enabled && body.text.includes('合成词');
      const disposition = blocked ? 'blocked' : body.text.includes('@') ? 'masked' : 'passed';
      const hit_count = disposition === 'passed' ? 0 : 1;
      record('test', disposition, hit_count);
      return json(200, {revision:policy.revision, disposition, hit_count,
        preview:blocked ? undefined : hit_count ? '联系 [隐藏]' : body.text});
    }
    assert.equal(req.method, 'PUT');
    policy = {...policy, revision:policy.revision + 1};
    if (pathname === '/api/admin/gateway/policy') {
      const group = body.redaction ? 'redaction' : 'protection';
      policy[group] = body[group];
      record(group, 'saved');
    } else {
      assert.equal(pathname, '/api/admin/gateway/glossary');
      if (body.action === 'replace') policy.glossary = {name:body.name, count:1, enabled:body.enabled};
      else if (body.action === 'remove') policy.glossary = null;
      else policy.glossary.enabled = body.action === 'enable';
      record(`glossary_${body.action}`, 'saved');
    }
    return json(200, policy);
  });
  const change = (selector, value) => js(`(() => {const input = document.querySelector(${JSON.stringify(selector)});
    input.value = ${JSON.stringify(value)}; input.dispatchEvent(new Event('input', {bubbles:true}));})()`);
  const narrow = async () => assert.equal(await js(`['html','main','dialog[open]'].every(selector => {
    const el = document.querySelector(selector); return !el || el.scrollWidth <= el.clientWidth + 1;
  })`), true, 'Narrow views must confine horizontal scrolling to table regions');
  const save = async (button, expected, revision) => {
    const before = reads;
    await click(button); await text(`当前修订 ${revision}`);
    assert.deepEqual(writes.at(-1), expected);
    assert.equal(reads, before + 1, 'A PUT receipt alone must not confirm a write');
  };
  win.setContentSize(1480, 900);
  await win.loadURL(`${origin}/#/gateway`); await click('数据脱敏'); await text('当前修订 0');
  await wait('innerWidth === 1480', 'Desktop masking viewport');
  const layout = () => js(`(() => {
    const rules = document.querySelector('[aria-labelledby="redaction-title"]');
    const glossary = document.querySelector('[aria-labelledby="glossary-title"]');
    const a = rules.getBoundingClientRect(), b = glossary.getBoundingClientRect();
    const rowCount = name => new Set([...rules.querySelectorAll('input[name=' + name + ']')]
      .map(input => input.closest('label').getBoundingClientRect().top)).size;
    return {white: [rules, glossary].every(card => getComputedStyle(card).backgroundColor === 'rgb(255, 255, 255)'),
      stacked: a.left === b.left && a.width === b.width && a.bottom < b.top,
      fields: rowCount('fields'), kinds: rowCount('kinds')};
  })()`);
  assert.deepEqual(await layout(), {white:true, stacked:true, fields:1, kinds:1}, 'Full-width rules and glossary cards use white panels and horizontal choices');
  win.setContentSize(390, 780);
  await wait('innerWidth === 390', 'Narrow masking viewport');
  assert.ok((await layout()).kinds > 1, 'Choices wrap on narrow screens');
  await narrow();
  await click('治理记录'); await text('暂无治理记录');
  await click('数据脱敏'); await text('暂无术语表');
  await js(`for (const selector of ['[name=enabled]', '[value=tool]', '[value=phone]']) document.querySelector(selector).click()`);
  await change('[name=replacement]', '[隐藏]');
  await save('保存脱敏规则', {expected_revision:0, redaction:{enabled:true, fields:['message','system'],
    kinds:['email','identity','bank_card','secret','ipv4'], replacement:'[隐藏]'}}, 1);
  await click('限流与重试'); await text('重试同一固定入口'); await narrow();
  assert.doesNotMatch(await mainText(), /备用渠道/);
  assert.equal(await js('!!document.querySelector("main input[type=checkbox]")'), false);
  await change('[name=requests_per_minute]', '45'); await change('[name=connect_retries]', '2');
  await save('保存请求保护', {expected_revision:1, protection:{...protection, requests_per_minute:45, connect_retries:2}}, 2);
  policy = {...policy, revision:3, protection:{...protection, timeout_seconds:19}};
  await change('[name=timeout_seconds]', '14'); await click('保存请求保护');
  await text('策略已变更'); await text('当前修订 3');
  assert.equal(await js('document.querySelector("[name=timeout_seconds]").value'), '19');
  assert.equal(writes.length, 3, 'Conflicts must not retry a stale write');
  assert.doesNotMatch(await mainText(), /raw-private-value/);
  await click('数据脱敏'); await text('当前修订 3');
  assert.equal(await js('document.querySelector("[name=replacement]").value'), '[隐藏]');
  await click('测试脱敏与拦截'); await text('运行测试');
  await change('[name=field]', 'system'); await change('[name=text]', '联系 demo@example.test');
  await click('运行测试'); await text('联系 [隐藏]'); await text('命中 1'); await narrow();
  assert.deepEqual(writes.at(-1), {expected_revision:3, field:'system', text:'联系 demo@example.test'});
  await change('[name=text]', '新样本');
  await wait(`!document.querySelector('dialog').innerText.includes('联系 [隐藏]')`, 'Editing must clear a stale preview');
  stalePreview = true; await click('运行测试'); await text('未取得有效测试结果');
  assert.doesNotMatch(await mainText(), /stale-private-value/);
  stalePreview = false; await click('运行测试'); await text('已通过'); await text('命中 0');
  await click('关闭');
  const beforeInvalid = writes.length;
  await click('上传术语表'); await text('原始文件不会另存');
  await js(`(() => {const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array([0xff])], 'invalid.txt'));
    document.querySelector('dialog [name=file]').files = dt.files;})()`);
  await click('确认上传'); await text('请选择不超过 64 KiB'); await click('关闭');
  assert.equal(writes.length, beforeInvalid, 'Invalid UTF-8 must not be silently converted into replacement characters');
  const upload = async (name, content, enabled, revision) => {
    const replacing = revision > 4;
    await click(replacing ? '替换术语表' : '上传术语表');
    await js(`(() => {const dt = new DataTransfer(); dt.items.add(new File([${JSON.stringify(content)}], '${name}'));
      const input = document.querySelector('dialog [name=file]'); input.files = dt.files;
      input.dispatchEvent(new Event('change', {bubbles:true}));
      const check = document.querySelector('dialog [name=enabled]'); if (check.checked !== ${enabled}) check.click();})()`);
    await narrow();
    await save(replacing ? '确认替换' : '确认上传', {expected_revision:revision - 1, action:'replace',
      name, format:name.split('.').pop(), content, enabled}, revision);
    await text(name);
  };
  await upload('旧表.txt', '样本', false, 4);
  assert.deepEqual(await list('[aria-label="当前术语表"] button'), ['启用','移除']);
  await upload('新表.csv', '术语\n合成词', true, 5);
  assert.deepEqual(await list('[aria-label="当前术语表"] button'), ['停用','移除']);
  await click('测试脱敏与拦截'); await change('[name=text]', '合成词'); await click('运行测试');
  await text('已拦截'); assert.doesNotMatch(await mainText(), /联系 \[隐藏\]|合成词/); await click('关闭');
  await save('停用', {expected_revision:5, action:'disable'}, 6);
  await save('启用', {expected_revision:6, action:'enable'}, 7);
  await click('移除'); await save('确认移除', {expected_revision:7, action:'remove'}, 8); await text('暂无术语表');
  await click('治理记录'); await text(actor); await text('移除术语表'); await text('已拦截'); await narrow();
  const rows = await list('table[aria-label="治理记录列表"] tbody tr');
  assert.equal(rows.length, 10); assert.match(rows[0], /移除术语表/); assert.match(rows.at(-1), /脱敏规则/);
  assert.doesNotMatch(await mainText(), /新样本|合成词|demo@example|联系 \[隐藏\]|新表.csv/);
  const newer = '8a36437b-1f54-476c-9d52-8a64dfebad12';
  events.unshift(...Array.from({length:50}, () => ({...events[0], actor:newer})));
  await click('刷新'); await text(newer); await click('下一页'); await text(actor);
  await click('上一页'); await text(newer);
  console.log('PASS: enterprise governance writes, conflict readback, local tests, glossary lifecycle and paged metadata work at 390px.');

  readError = 403; await click('数据脱敏'); await text('无权限访问');
  assert.doesNotMatch(await mainText(), /保存脱敏规则|raw-private-value/);
  role = 'superadmin'; readError = undefined;
  await win.loadURL(`${origin}/?super#/gateway`); await click('数据脱敏'); await text('当前修订 8');
  await change('[name=replacement]', '***'); readError = 500;
  await click('保存脱敏规则'); await text('网关策略暂不可用');
  assert.doesNotMatch(await mainText(), /已保存并回读|raw-private-value/);
  readError = undefined; await click('重试'); await text('当前修订 9');
  hold = true;
  await js(`window.fetch = ((fetch) => (url, options) => {
    if (options.method === 'POST') options.signal.addEventListener('abort', () => window.testAborted = true);
    return fetch(url, options);
  })(window.fetch); void 0`);
  await click('测试脱敏与拦截'); await change('[name=text]', '模拟请求'); await click('运行测试');
  for (let i = 0; !release && i < 100; i++) await delay(10);
  assert.ok(release);
  await js('location.hash = "/settings"');
  await wait('window.testAborted', 'Leaving governance must abort the pending test');
  hold = false; release(json(401, {})); await text('后台管理员');
  readError = 401; await click('网关治理'); await click('数据脱敏'); await text('管理会话已过期');
  console.log('PASS: forbidden and failed readbacks fail closed; only an active gateway 401 expires the session.');
}

async function masking({win, origin, js, text, wait, click, serve, mainText, list}) {
  const stamp = '2026-12-13T09:00:00Z';
  const key = '1797161399999999999';
  const marker = '{{EMAIL_abcdefgh}}';
  const warning = '{{TERM_abcdefgh}}';
  const testValue = {kind:'EMAIL', by:'rule', n:3, back:1, placeholder:marker, warned:false};
  const values = [testValue, {kind:'TERM', by:'word', n:1, back:null, placeholder:warning, warned:true},
    {kind:'PHONE', by:'rule', n:1, back:null, placeholder:'unsafe-detail-placeholder', warned:false}];
  const record = {key, t:stamp, agent:'fixture-client', provider:'fixture-provider', model:'fixture-model', n:4,
    blocked:false, took:0.125, values, original:'unsafe-detail-body', sent:'unsafe-detail-sent'};
  const older = {...record, key:'1797161300000000001', model:'older-model', blocked:true};
  const summary = {n:4, requests:1, distinct:2, days:[{day:'2026-12-12', n:0, requests:0, distinct:0},
    {day:'2026-12-13', n:4, requests:1, distinct:2}], agents:[{name:record.agent, n:4}], providers:[{name:record.provider, n:4}],
    kinds:[{name:'EMAIL', n:3}, {name:'PHONE', n:1}], by:{rule:2}, checked:[{name:record.agent, looked:3, masked:1, whole:0}],
    values:[{kind:'EMAIL', by:'rule', n:3, requests:1, last:stamp, original:'unsafe-summary-value'}], restored:null};
  const reads = [];
  let resultStatus = 200, detailStatus = 200, heldDetail, holdDetail = false;
  let emptySummary = false;
  let holdLive = false, heldSummary, heldRecords;
  serve(req => {
    assert.equal(req.method, 'GET');
    const {pathname, searchParams} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {role:'admin', csrf_token:'masking-fixture'});
    if (['/api/admin/gateway/channels', '/api/admin/gateway/policy'].includes(pathname)) return json(503, {});
    const operation = pathname.replace('/api/admin/gateway/masking/', '');
    const params = Object.fromEntries(searchParams);
    reads.push([operation, params]);
    if (operation === 'summary') {
      if (emptySummary) return json(200, {...summary, n:0, requests:0, distinct:0, agents:[], providers:[], kinds:[], by:{}, checked:[], values:[], days:summary.days.slice(0, 1)});
      if (holdLive) return new Promise(resolve => {heldSummary = resolve;});
      return json(200, {...summary, n:params.days === '30' ? 34 : 4});
    }
    if (operation === 'records') {
      if (holdLive) return new Promise(resolve => {heldRecords = resolve;});
      if (resultStatus !== 200) return json(resultStatus, {detail:'unsafe-record-error'});
      if (params.agent || params.by || params.kind) return json(200, {records:[], more:false});
      if (params.before) return json(200, {records:[older], more:false});
      return json(200, {records:[record], more:true});
    }
    assert.equal(operation, 'record');
    if (params.key === older.key) return json(200, older);
    assert.deepEqual(params, {key});
    if (holdDetail) return new Promise(resolve => {heldDetail = resolve;});
    if (detailStatus !== 200) return json(detailStatus, {detail:'unsafe-detail-error'});
    return json(200, record);
  });
  const narrow = () => js(`innerWidth === 375 && ['html', 'main', '.mask-overview', '.mask-detail', '.mask-columns', '.mask-content'].every(selector => {
    const node = document.querySelector(selector); return !node || node.scrollWidth <= node.clientWidth + 1;
  })`);
  win.setContentSize(375, 780);
  await win.loadURL(`${origin}/#/gateway`);
  await text('fixture-model'); await text('每日脱敏次数'); await text('暂无数据');
  assert.deepEqual(await list('.mask-metrics dd'), ['4', '1', '2', '暂无数据']);
  assert.equal(await js(`!!document.querySelector('.mask-trend details')`), false, 'Daily data control should be absent from the chart');
  assert.deepEqual(await js(`[...document.querySelectorAll('.mask-chart-bars [role="img"]')].map(bar => bar.getAttribute('aria-label'))`),
    ['2026-12-12 · 0 次', '2026-12-13 · 4 次']);
  assert.deepEqual(await list('[aria-label="客户端经 Magpie 路由至提供商"] > *'), ['客户端fixture-client4', 'Magpie', '提供商fixture-provider4']);
  assert.deepEqual(reads.slice().sort(), [['records', {limit:'50'}], ['summary', {days:'7'}]]);
  assert.equal(await narrow(), true);
  await click('脱敏观测'); await click('近 7 天'); await click('按请求');
  assert.equal(reads.length, 2, 'Repeating the active view and period must reuse the current readings');
  await click('近 30 天'); await text('34');
  assert.deepEqual(reads.at(-1), ['summary', {days:'30'}]);
  await click('按命中值');
  await wait('!!document.querySelector(\'table[aria-label="命中值统计"] tbody time\')', 'Native value counts should render');
  assert.doesNotMatch(await mainText(), /unsafe-|\{\{EMAIL/);
  assert.equal(reads.length, 3);
  await click('按请求'); await text('fixture-model');
  await js(`(() => {const node = document.querySelector('input[type=search]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(node, 'no-such-model');
    node.dispatchEvent(new Event('input', {bubbles:true}));})()`);
  await text('本页无匹配请求');
  assert.deepEqual(reads.at(-1), ['records', {limit:'50'}]);
  assert.equal(reads.length, 4, 'Free-text search must remain on the page');
  await js(`(() => {const node = document.querySelector('input[type=search]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(node, '');
    node.dispatchEvent(new Event('input', {bubbles:true}));})()`);
  await click('下一页'); await text('older-model'); await text('已拦截');
  assert.deepEqual(reads.at(-1), ['records', {limit:'50', before:key}]);
  const openRequest = async () => js(`document.querySelector('[aria-label="脱敏请求列表"] button').click()`);
  await openRequest(); await text('检测命中');
  assert.equal(await js(`!!document.querySelector('dialog[open]') || !!document.querySelector('.mask-overview')`), false);
  assert.equal(await js(`!!document.querySelector('[aria-label="请求内容视图"]')`), false);
  assert.deepEqual(reads.at(-1), ['record', {key:older.key}]);
  assert.deepEqual(await list('.mask-comparison code'), [], 'A blocked request must not show a sent replacement');
  await js(`document.querySelector('.mask-detail nav button').click()`); await click('上一页'); await text('fixture-model');
  const client = `document.querySelector('.mask-flow [aria-label="客户端"] button')`;
  assert.equal(await js(`${client}?.getAttribute('aria-pressed')`), 'false', 'Flow nodes must be usable as record filters');
  await js(`${client}.click()`);
  await text('暂无脱敏请求');
  assert.deepEqual(reads.at(-1), ['records', {limit:'50', agent:'fixture-client'}]);
  assert.equal(await js(`${client}.getAttribute('aria-pressed')`), 'true');
  await click('按命中值');
  await wait(`!!document.querySelector('table[aria-label="命中值统计"]')`, 'Filtered view can show the value summary');
  assert.equal(await js(`${client}.getAttribute('aria-pressed')`), 'true');
  await click('按请求'); await text('暂无脱敏请求');
  await js(`document.querySelector('[aria-label="移除客户端筛选：fixture-client"]').click()`);
  await text('fixture-model');
  await js(`document.querySelector('[aria-label="脱敏请求列表"] button').focus()`);
  await openRequest(); await text(marker); await text('0.125 毫秒'); await text('仅提醒');
  assert.deepEqual(reads.at(-1), ['record', {key}]);
  assert.deepEqual(await list('[aria-label="请求处理流程"] li strong'), ['收到', '发现 3 个值', '替换 4 处', '发送模型', '回复还原']);
  assert.deepEqual(await list('.mask-comparison code'), [marker, '暂无占位符']);
  assert.doesNotMatch(await mainText(), /unsafe-|TERM_abcdefgh/);
  assert.equal(await narrow(), true);
  await js(`document.querySelector('.mask-detail nav button').click()`);
  assert.equal(await js('document.activeElement.dataset.request'), key);
  detailStatus = 404; await openRequest(); await text('未找到脱敏请求');
  assert.doesNotMatch(await mainText(), /unsafe-|EMAIL_abcdefgh/);
  await js(`document.querySelector('.mask-detail nav button').click()`);
  detailStatus = 403; await openRequest(); await text('当前账号无法读取脱敏请求详情');
  assert.doesNotMatch(await mainText(), /unsafe-|EMAIL_abcdefgh/);
  await js(`document.querySelector('.mask-detail nav button').click()`);
  holdDetail = true; detailStatus = 200;
  await js(`window.fetch = ((fetch) => (url, options) => {
    if (String(url).includes('/masking/record?')) options.signal.addEventListener('abort', () => window.detailAborted = true);
    return fetch(url, options);
  })(window.fetch); void 0`);
  await openRequest();
  for (let i = 0; !heldDetail && i < 100; i++) await delay(10);
  assert.ok(heldDetail);
  await js(`document.querySelector('.mask-detail nav button').click()`); await wait('window.detailAborted', 'Closing details must cancel its exact request');
  heldDetail(json(401, {})); holdDetail = false;
  resultStatus = 503; await click('刷新记录'); await text('脱敏请求暂不可用'); await text('34');
  assert.doesNotMatch(await mainText(), /unsafe-|fixture-model|管理会话已过期/);
  emptySummary = true; await click('刷新概览'); await text('本期未记录脱敏命中');
  emptySummary = false;
  resultStatus = 401; await click('刷新记录'); await text('管理会话已过期');
  console.log('PASS: Magpie observation uses native summary, sparse filters and exact cursors; only replacements enter comparison, with narrow, denied, unavailable and expired states.');

  const debuggerClient = win.webContents.debugger;
  debuggerClient.attach('1.3');
  await debuggerClient.sendCommand('Page.enable');
  const {identifier} = await debuggerClient.sendCommand('Page.addScriptToEvaluateOnNewDocument', {source:`(() => {
    const start = window.setInterval.bind(window), stop = window.clearInterval.bind(window);
    const ticks = new Map();
    window.setInterval = (fn, ms, ...args) => {
      if (ms !== 15000) return start(fn, ms, ...args);
      const id = start(() => {}, 60000); ticks.set(id, () => fn(...args)); return id;
    };
    window.clearInterval = id => { ticks.delete(id); stop(id); };
    window.advanceObservation = () => { for (const tick of [...ticks.values()]) tick(); };
    window.setObservationHidden = hidden => {
      Object.defineProperty(document, 'hidden', {configurable:true, value:hidden});
      document.dispatchEvent(new Event('visibilitychange'));
    };
    window.setObservationHidden(false);
  })()`});
  try {
    resultStatus = 200;
    await win.loadURL(`${origin}/?live#/gateway`);
    await text('fixture-model'); await text('每日脱敏次数');
    assert.equal(await js('typeof window.advanceObservation'), 'function', 'Live clock fixture must initialize before the app');
    const tick = () => js('window.advanceObservation()');
    holdLive = true;
    await tick();
    for (let i = 0; (!heldSummary || !heldRecords) && i < 100; i++) await delay(10);
    assert.ok(heldSummary && heldRecords, 'Visible observation must reread summary and first-page records after 15 seconds');
    assert.deepEqual(await list('.mask-metrics dd'), ['4', '1', '2', '暂无数据']);
    await text('fixture-model');
    const busyReads = reads.length;
    await tick();
    assert.equal(reads.length, busyReads, 'A slow refresh must not be duplicated by the next tick');
    holdLive = false;
    const overflowProviders = [...summary.providers, {name:'second-fixture', n:3},
      {name:'third-fixture', n:2}, {name:'fourth-fixture', n:1}];
    heldSummary(json(200, {...summary, n:17, providers:overflowProviders}));
    heldRecords(json(200, {records:[{...record, model:'live-updated-model'}], more:true}));
    await text('live-updated-model');
    assert.deepEqual(await list('.mask-metrics dd'), ['17', '1', '2', '暂无数据']);
    await text('另 1 项');
    await wait(`!!document.querySelector('.mask-flow details summary')`, 'Counts outside the diagram must remain discoverable');
    await js(`document.querySelector('.mask-flow details summary').click()`);
    await text('fourth-fixture');
    assert.ok((await list('.mask-flow details button')).includes('fourth-fixture1'));

    let prior = reads.length;
    await js('window.setObservationHidden(true)'); await tick(); await delay(80);
    assert.equal(reads.length, prior, 'No background refresh while the document is hidden');
    await js('window.setObservationHidden(false)');
    await js(`window.fetch = ((fetch) => (url, options) => {
      if (String(url).includes('/masking/summary?') || String(url).includes('/masking/records?')) {
        options.signal.addEventListener('abort', () => window.cancelledObservation = (window.cancelledObservation ?? 0) + 1);
      }
      return fetch(url, options);
    })(window.fetch); void 0`);
    holdLive = true; heldSummary = undefined; heldRecords = undefined;
    await tick();
    for (let i = 0; (!heldSummary || !heldRecords) && i < 100; i++) await delay(10);
    assert.ok(heldSummary && heldRecords, 'A refresh must be pending before opening the detail');
    await openRequest(); await text('怎么遮的');
    await wait('window.cancelledObservation === 2', 'Opening details must abort both active background reads');
    holdLive = false;
    heldSummary(json(401, {})); heldRecords(json(401, {}));
    prior = reads.length; await tick(); await delay(80);
    assert.equal(reads.length, prior, 'No overview or list refresh while reviewing a record');
    await js(`document.querySelector('.mask-detail nav button').click()`); await text('live-updated-model');
    assert.equal(await js(`document.querySelector('.mask-flow details').open`), true, 'Returning to the list must preserve the open flow panel and scroll geometry');
    await click('下一页'); await text('older-model');
    prior = reads.length; await tick();
    for (let i = 0; reads.length === prior && i < 100; i++) await delay(10);
    assert.deepEqual(reads.slice(prior), [['summary', {days:'7'}]], 'Historical cursor must not be reread or reset by live refresh');
    await text('older-model');
    prior = reads.length;
    await js(`(() => {const original = location.hash;
      history.replaceState(null, '', '#/overview'); window.advanceObservation();
      history.replaceState(null, '', original);
    })()`);
    await delay(80);
    assert.equal(reads.length, prior, 'A hash change supersedes the read even before the old route is unmounted');
    await debuggerClient.sendCommand('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion', value:'reduce'}]});
    assert.equal(await js(`getComputedStyle(document.querySelector('.mask-flow-strand')).animationName`), 'none');
    await click('数据脱敏'); await text('网关策略暂不可用');
    prior = reads.length; await tick(); await delay(80);
    assert.equal(reads.length, prior, 'Leaving the masking view must dispose of its refresher');
  } finally {
    await debuggerClient.sendCommand('Page.removeScriptToEvaluateOnNewDocument', {identifier});
    debuggerClient.detach();
  }
  console.log('PASS: visible 15-second refresh preserves displayed data, pauses on hidden and detail views, and leaves historical pagination in place.');
}
