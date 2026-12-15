const assert = require('node:assert/strict');
const { json, delay } = require('./run.cjs');

const bounds = {from:'2026-12-05T00:00:00+08:00', to:'2026-12-11T08:00:00Z'};
const longWindow = {from:'2026-11-12T00:00:00Z', to:'2026-12-12T00:00:00Z'};
const coverage = {source:'ajazz_usage_projection', status:'complete', collecting_since:bounds.from, projected_through:bounds.to, has_gaps:false};
const research = {id:'2b423431-2217-48fb-804e-1eb5d2f1bb0e', name:'研发部'};
const product = {id:'eeb9d8b3-a724-4a1f-91d6-b657e80c65bd', name:'产品部'};
const person = {id:'9fc16c54-77e8-402e-830a-39672274e492', name:'研发员工甲', department_id:research.id, department:research.name, status:'active'};
const colleague = {id:'00d3bf83-27c5-4f80-8d21-a88c04849973', name:'研发员工乙', department_id:research.id, department:research.name, status:'active'};
const other = {id:'cce105be-4b80-41ef-b19c-7e2a1a9b3d18', name:'产品员工甲', department_id:product.id, department:product.name, status:'active'};
const model = 'fixture/model-a';
const slowModel = 'fixture/slow';
const calls = [
  ['90fbe02f-fef3-4edc-92c8-416810bfb2a0', person, 200, 'completed'],
  ['3c59bd01-a9d9-44b3-8835-24928ac4ce89', colleague, 800, 'completed'],
  ['2f6d49a8-4624-415e-a723-4f0dfbd59d70', other, 40, 'failed'],
].map(([id, employee, tokens, status]) => ({
  call_id:id, employee_id:employee.id, employee_name:employee.name, department_id:employee.department_id,
  department_name:employee.department, model_id:model, started_at:'2026-12-11T07:05:00Z', dispatched:true,
  status, duration_ms:23, error_category:status === 'failed' ? 'upstream_error' : null,
  input_tokens:tokens === 200 ? 150 : tokens, output_tokens:tokens === 200 ? 50 : 0, total_tokens:tokens, usage_status:'confirmed', raw_error:'PRIVATE_RAW_ERROR',
  cost_usd:id.startsWith('90') ? '0.00000000000001' : id.startsWith('3c') ? '0.00000000000000' : null,
  price_version:id.startsWith('2f') ? null : 'fixture-rate-v1',
  input_usd_per_million:'0.125', output_usd_per_million:'0.875',
}));
const sum = rows => rows.reduce((total, row) => total + row.total_tokens, 0);
const pricing = rows => ({
  cost_usd:rows.some(row => row.cost_usd === calls[0].cost_usd) ? calls[0].cost_usd :
    rows.some(row => row.cost_usd === calls[1].cost_usd) ? calls[1].cost_usd : null,
  unpriced_calls:rows.filter(row => row.cost_usd === null).length,
});

module.exports = async ({ win, origin, serve, js, click, fill, text, wait }) => {
  const queries = [];
  let signedIn = true, held, coverageStatus = 'complete', expireFrom = false, summaryUnknowns = false;
  let gatewayReadAt = bounds.to, holdOverview = false, releaseOverview, deniedReport;
  let holdDepartmentTrend = false, releaseDepartmentTrend, transferred = false;
  let holdDepartmentSummary = false, releaseDepartmentSummary, sameNames = false, retired = false;
  const twinDept = {...research, id:'2b423431-2217-48fb-804e-1eb5d2f1bb0f'};
  const twin = {...person, id:'9fc16c54-77e8-402e-830a-39672274e493', department_id:twinDept.id};
  const twinCall = {...calls[0], call_id:'90fbe02f-fef3-4edc-92c8-416810bfb2a1', employee_id:twin.id, department_id:twinDept.id};
  const metrics = {calls:3, errors:1, input_tokens:990, output_tokens:50};
  serve(req => {
    const { pathname, searchParams: params } = new URL(req.url);
    if (!signedIn) return json(401, {});
    if (pathname === '/api/admin/auth/me') return json(200, {csrf_token:'test-session', role:'admin'});
    if (sameNames && pathname === '/api/admin/employees') return json(200, {items:[person, colleague, other, twin], total:4});
    if (pathname === '/api/admin/departments') return json(200, {items:sameNames ? [research, product, twinDept] : [research, product]});
    if (pathname === '/api/admin/employees') return json(200, {items:[transferred ? {...person, department_id:product.id, department:product.name} : person, colleague, other], total:3});
    if (pathname === '/api/admin/models') return json(200, {writes_enabled:false, items:(retired ? [slowModel] : [model, slowModel]).map(id => ({
      id, display_name:id, capabilities:{text:true, image:false, streaming:true},
    }))});
    const query = Object.fromEntries(params);
    queries.push({pathname, query});
    if (pathname === '/api/admin/usage/reconciliation') return json(200, {
      model_id:model, period:'7d', window:bounds, coverage, reason:null,
      ledger:{calls:3, tokens:24, unpriced:1, cost_usd:'0.000028'},
      magpie:{calls:4, tokens:31, unpriced:2, cost_usd:'0.125'}, difference:{calls:1, tokens:7, unpriced:1},
    });
    if (pathname === '/api/admin/overview') {
      const reading = json(200, {state:'available', scope:'dedicated', read_at:gatewayReadAt,
        since:bounds.from, period:query.period, bucket:'day', metrics, series:[{...metrics, time:bounds.from, cost_usd:0.00516}],
        quality:{success_percent:66.67}, pricing:{currency:'USD', cost_usd:0.00516, unpriced_calls:1},
      });
      if (holdOverview) return new Promise(resolve => { releaseOverview = () => resolve(reading); });
      return reading;
    }
    if (deniedReport === (query.group_by ?? pathname)) return json(403, {detail:'PRIVATE_RAW_ERROR'});
    if (expireFrom && query.from) return json(422, {error:{code:'invalid_window'}});
    if (query.model_id === slowModel) return new Promise(resolve => { held = resolve; });
    const rows = (sameNames ? [...calls, twinCall] : calls).filter(row => (!query.employee_id || query.employee_id === row.employee_id)
      && (!query.department_id || query.department_id === row.department_id)
      && (!query.model_id || query.model_id === row.model_id)
      && (!query.status || query.status === row.status)
      && (!query.call_id || query.call_id === row.call_id));
    const window = {from:query.from ?? bounds.from, to:query.to ?? bounds.to, timezone:'UTC'};
    const meta = {window, coverage:{...coverage, status:coverageStatus, has_gaps:coverageStatus !== 'complete'}};
    if (pathname === '/api/admin/usage/trend') {
      const time = '2026-12-11T00:00:00Z';
      const key = query.dimension === 'department' ? 'department_id' : 'model_id';
      const groups = [...new Set(rows.map(row => row[key]))].map(id => {
        const matching = rows.filter(row => row[key] === id);
        return {id, name:query.dimension === 'department' ? matching[0].department_name : id, matching};
      });
      if (!rows.length && coverageStatus !== 'complete') return json(200, {...meta, bucket:query.bucket,
        points:[{time, input_tokens:null, output_tokens:null}],
        totals:{dispatched_calls:null, successful_calls:null, confirmed_tokens:null, pending_usage_calls:null, cost_usd:null, unpriced_calls:null},
        analysis:{series:[], points:[{time, values:[]}]},
      });
      const response = json(200, {...meta, bucket:query.bucket,
        points:[{time, input_tokens:rows.reduce((n, row) => n + row.input_tokens, 0),
          output_tokens:rows.reduce((n, row) => n + row.output_tokens, 0)}],
        totals:{dispatched_calls:rows.length, successful_calls:rows.filter(row => row.status === 'completed').length,
          confirmed_tokens:query.from === longWindow.from ? 1234567890123 : sum(rows), pending_usage_calls:0, ...pricing(rows)},
        analysis:query.dimension ? {
          series:groups.map(({id, name, matching}) => ({id, name, dispatched_calls:matching.length})),
          points:[
            ...(query.from === longWindow.from ? Array.from({length:29}, (_, i) => ({
              time:new Date(Date.parse(longWindow.from) + i * 86400000).toISOString(),
              values:groups.map(({id}) => ({series_id:id, dispatched_calls:null, cost_usd:null, unpriced_calls:null})),
            })) : []),
            // Covered idle buckets carry zero cost even when every actual dispatch is unpriced.
            ...(query.department_id === product.id && rows.length && coverageStatus === 'complete' ? [{
              time:'2026-12-10T00:00:00Z',
              values:groups.map(({id}) => ({series_id:id, dispatched_calls:0, cost_usd:'0', unpriced_calls:0})),
            }] : []),
            {time, values:groups.map(({id, matching}) => ({
              series_id:id, dispatched_calls:matching.length, ...pricing(matching),
            }))},
          ],
        } : undefined,
      });
      if (holdDepartmentTrend && query.dimension === 'department') {
        return new Promise(resolve => { releaseDepartmentTrend = () => resolve(response); });
      }
      return response;
    }
    let items = rows;
    if (pathname === '/api/admin/usage') {
      const groupBy = query.group_by;
      const key = `${groupBy}_id`;
      items = [...new Set(rows.map(row => row[key]))].map(group_id => {
        const matching = rows.filter(row => row[key] === group_id);
        return {group_id, group_name:matching[0][`${groupBy}_name`], dispatched_calls:matching.length,
          successful_calls:matching.filter(row => row.status === 'completed').length,
          abnormal_calls:matching.filter(row => row.status !== 'completed').length, pending_usage_calls:0, confirmed_tokens:sum(matching),
          confirmed_input_tokens:matching.reduce((n, row) => n + row.input_tokens, 0),
          confirmed_output_tokens:matching.reduce((n, row) => n + row.output_tokens, 0), ...pricing(matching)};
      });
      if (summaryUnknowns) items = items.map(row => {
        const value = [person.id, research.id].includes(row.group_id) ? null : 0;
        return {...row, confirmed_tokens:value, confirmed_input_tokens:value, confirmed_output_tokens:value};
      });
      if (query.sort === 'confirmed_tokens') items.sort((a, b) => b.confirmed_tokens - a.confirmed_tokens);
    } else assert.equal(pathname, '/api/admin/calls');
    const page = Number(query.page), page_size = Number(query.page_size);
    const response = json(200, {...meta, group_by:query.group_by, items:items.slice((page - 1) * page_size, page * page_size),
      total:items.length, page, page_size});
    if (holdDepartmentSummary && query.group_by === 'department') {
      return new Promise(resolve => { releaseDepartmentSummary = () => resolve(response); });
    }
    return response;
  });
  const navigate = hash => js(`location.hash = ${JSON.stringify(hash)}; void 0`);
  const select = (name, value) => js(`{
    const field = document.querySelector('select[name="${name}"]');
    field.value = ${JSON.stringify(value)};
    field.dispatchEvent(new Event('change', {bubbles:true}));
  }`);
  const last = name => queries.findLast(entry => entry.pathname === '/api/admin/' + name)?.query;
  const period = () => js(`document.querySelector('[aria-label="时间范围"] [aria-pressed="true"]').textContent`);
  const current = () => js('Object.fromEntries(new URLSearchParams(location.hash.split("?")[1]))');
  const persons = () => js(`[...document.querySelectorAll('[aria-label="个人消耗明细"] tbody tr')].map(row => row.dataset.groupId)`);
  const hasChart = count => wait(`document.querySelector('[aria-label="部门调用分析"] small')?.textContent === '已派发 ${count} 次'
    && !!document.querySelector('[aria-label="部门调用分析"] .usage-plot svg')`, `Expected ${count} dispatches in department analysis`);
  await win.loadURL(`${origin}/#/overview`);
  await text('研发部');
  await click('今天'); await text('研发部');
  await click('近 7 天'); await text('研发部');
  await js(`document.querySelector('[aria-label="部门消耗 Top 3"] a').click()`);
  await text('个人消耗明细');
  assert.equal(await js(`document.querySelector('[aria-label="图表统计维度"] [aria-pressed="true"]').textContent`), '按部门');
  await hasChart(2);
  assert.deepEqual(await js(`[...document.querySelectorAll('.usage-report section[aria-label]')].map(node => node.getAttribute('aria-label')).slice(1, 4)`),
    ['消耗分布', '部门调用分析', '个人消耗明细']);
  await text('USD 0.00000000000001');
  const breakdown = (groupId, heading) => js(`(() => {
    const table = document.querySelector('[aria-label="${heading}"] table');
    const headers = [...table.tHead.rows[0].cells].map(cell => cell.textContent);
    const cells = [...table.querySelector('tr[data-group-id="${groupId}"]').cells];
    return ['成功请求', '异常请求', '已确认输入 Token', '已确认输出 Token'].map(label => cells[headers.indexOf(label)]?.textContent ?? null);
  })()`);
  await wait(`!!document.querySelector('[aria-label="部门消耗排行"] tr[data-group-id="${research.id}"]')`, 'Department breakdown loaded');
  assert.deepEqual(await breakdown(person.id, '个人消耗明细'), ['1', '0', '150', '50']);
  assert.deepEqual(await breakdown(research.id, '部门消耗排行'), ['2', '0', '950', '50']);
  console.log('PASS: employee and department summaries expose successful/abnormal counts and confirmed input/output Tokens separately.');
  assert.ok(await js(`document.querySelector('tr[data-group-id="${colleague.id}"]').innerText.includes('USD 0')`));
  assert.equal(await period(), '近 7 天');
  assert.deepEqual(await current(), {period:'7d', ...bounds, departmentId:research.id});
  assert.equal(last('usage/trend').department_id, research.id);
  assert.equal(last('usage/trend').from, bounds.from);
  assert.equal(last('usage/trend').to, bounds.to);
  await wait(`!!document.querySelector('[name=employeeId] option[value="${colleague.id}"]')`, 'Enterprise roster loaded');
  assert.deepEqual(await js('[...document.querySelector("[name=employeeId]").options].map(option => option.textContent)'),
    ['全体员工', person.name, colleague.name, other.name]);
  assert.ok(await js(`new Set([...document.querySelectorAll('.workspace-filters .workspace-segment, .workspace-filters select')]
    .map(control => Math.round(control.getBoundingClientRect().top / 5))).size === 1`));
  console.log('PASS: the 7-day research link applies exact dates and department, and the desktop filters fit in one row.');

  await select('employeeId', person.id);
  await hasChart(1);
  assert.equal(await js(`!!document.querySelector('.workspace-filters [role=status]')`), false, 'Unique filters keep their original labels');
  assert.deepEqual(await persons(), [person.id]);
  assert.equal(last('usage/trend').employee_id, person.id);
  await click('面积图');
  assert.ok(await js(`!!document.querySelector('[aria-label="消耗分布"] svg circle')`));
  await click('柱状图');
  assert.ok(await js(`!!document.querySelector('[aria-label="消耗分布"] svg rect')`));
  await js(`document.querySelector('[aria-label="消耗分布"] .usage-plot').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight', bubbles:true}))`);
  await text('2026-12-11 00:00 UTC');
  await click('数据表');
  const spendCell = () => js(`document.querySelector('[aria-label="消耗分布"] dialog[open] tbody td').textContent`);
  assert.equal(await spendCell(), 'USD 0.00000000000001（0 次未计价）');
  await click('关闭');
  await click('按模型');
  await click('调用次数排行');
  await wait(`document.querySelector('[aria-label="调用次数排行"] tbody')?.textContent.includes(${JSON.stringify(model)})`, 'Model rank is ready');
  const chartLayout = () => js(`(() => {
    const bounds = selector => {
      const {top, left, width, height} = document.querySelector(selector).getBoundingClientRect();
      return {top, left, width, height};
    };
    return ['.workspace-metrics', '.usage-chart-group > .usage-chart-segment', '.usage-chart-group > .usage-chart-panel',
      '.usage-chart-group > .usage-chart-panel + .usage-chart-panel', '[aria-label="个人消耗明细"]'].map(bounds);
  })()`);
  const readyChartLayout = await chartLayout();
  holdDepartmentTrend = true;
  await click('按部门'); await text('部门调用分析');
  for (let n = 0; !releaseDepartmentTrend && n < 100; n++) await delay(10);
  assert.ok(releaseDepartmentTrend, 'The department request must be in flight');
  assert.equal(await js(`document.querySelector('[aria-label="部门调用分析"]').innerText.includes(${JSON.stringify(model)})`), false,
    'Pending department analysis must not relabel the previous model result');
  await wait(`document.querySelector('[aria-label="部门调用分析"] [role=status]')?.innerText.includes('正在加载')`,
    'A slow dimension change must distinguish loading from empty data');
  assert.deepEqual(await chartLayout(), readyChartLayout, 'A delayed dimension change must preserve the chart and table positions');
  holdDepartmentTrend = false; releaseDepartmentTrend();
  await click('调用次数排行');
  await wait(`document.querySelector('[aria-label="调用次数排行"] tbody')?.textContent.includes('研发部')`, 'Department rank uses the filtered dispatches');
  assert.equal(last('usage/trend').dimension, 'department');
  await click('调用次数分布');
  await wait(`!!document.querySelector('[aria-label="部门调用分析"] .usage-plot svg rect')`, 'Department dispatch bars');
  gatewayReadAt = '2026-12-11T08:10:00Z';
  holdOverview = true;
  await click('平台概览');
  for (let n = 0; !releaseOverview && n < 100; n++) await delay(10);
  assert.ok(releaseOverview, 'The returned preset must check the current reading');
  assert.equal(last('overview').period, '7d');
  assert.equal(await js(`!!document.querySelector('main time, .workspace-metrics, .workspace-warning')`), false,
    'Do not show cached metrics or drilldowns while checking access');
  holdOverview = false; releaseOverview();
  await text('研发部');
  assert.match(await js(`document.querySelector('main').innerText`), /上次快照/);
  assert.equal(await js(`document.querySelector('main time').dateTime`), bounds.to);
  assert.equal(await period(), '近 7 天');
  assert.equal(last('overview').employee_id, undefined);
  assert.equal(last('usage').employee_id, undefined);
  assert.equal(last('usage').from, bounds.from);
  assert.equal(last('usage').to, bounds.to);
  assert.equal(await js(`document.querySelector('.workspace-metrics dd').textContent`), '3');
  await click('用量详情'); await hasChart(1);
  assert.equal((await current()).employeeId, person.id);
  assert.equal((await current()).departmentId, research.id);
  await click('平台概览'); await text('产品部');
  await js(`[...document.querySelectorAll('[aria-label="部门消耗 Top 3"] a')].find(link => link.textContent.includes('产品部')).click()`);
  await hasChart(1);
  await text('1 次未计价');
  const distribution = 'section[aria-label="消耗分布"]';
  const selectedMetric = () => js(`document.querySelector('${distribution} [aria-label="消耗分布指标"] [aria-pressed="true"]')?.textContent`);
  const distributionCells = () => js(`[...document.querySelectorAll('${distribution} dialog[open] tbody td')].map(td => td.textContent)`);
  await wait(`!!document.querySelector('${distribution} .usage-plot svg rect')`, 'Unpriced dispatches must render a request bar despite idle zero-cost buckets');
  assert.equal(await selectedMetric(), '已派发请求数');
  assert.match(await js(`document.querySelector('${distribution} small').innerText`), /暂无已计价金额.*已派发请求数/);
  await js(`document.querySelector('${distribution} .usage-plot').focus()`);
  await js(`document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowLeft', bubbles:true}))`);
  await wait(`document.querySelector('${distribution} [role=status] b')?.textContent === '1'`, 'Keyboard inspection reads the dispatched count');
  await click('数据表');
  assert.match(await js(`document.querySelector('dialog[open] h2').textContent`), /已派发请求/);
  assert.deepEqual(await distributionCells(), ['0', '1']);
  await click('关闭');
  await click('内部估算费用');
  await text('当前可见系列暂无已计价金额。');
  await click('数据表');
  assert.deepEqual(await distributionCells(), ['USD 0（0 次未计价）', '—（1 次未计价）']);
  await click('关闭');
  await click('已派发请求数');
  await click('按模型');
  await wait(`!!document.querySelector('${distribution} .usage-plot svg rect') &&
    document.querySelector('${distribution} .usage-chart-legend')?.innerText.includes(${JSON.stringify(model)})`, 'Model request distribution is available');
  assert.equal(await selectedMetric(), '已派发请求数');
  console.log('PASS: unpriced usage defaults to dispatched requests with an explanation and preserves missing cost separately from idle zero.');
  assert.deepEqual(await persons(), [other.id]);
  assert.deepEqual(await breakdown(other.id, '个人消耗明细'), ['0', '1', '40', '0']);
  assert.equal((await current()).employeeId, undefined);
  assert.equal((await current()).departmentId, product.id);
  console.log('PASS: employee scope reaches trend and tables, overview remains global, and sidebar memory yields to a new department drilldown.');

  await click('平台概览'); await text('1 次失败请求');
  await js('document.querySelector(".workspace-warning").click()');
  await text(calls[2].call_id);
  assert.equal(await period(), '近 7 天');
  assert.deepEqual(last('calls'), {...bounds, status:'failed', page:'1', page_size:'20'});
  assert.equal(await js('document.querySelector("[name=status]").value'), 'failed');
  assert.equal(await js(`(() => {
    const table = document.querySelector('[aria-label="AI 调用日志表格"] table');
    const column = [...table.tHead.rows[0].cells].findIndex(cell => cell.textContent === '员工');
    return table.tBodies[0].rows[0].cells[column]?.textContent;
  })()`), other.name);
  await fill('callId', calls[2].call_id); await click('查询');
  await text(calls[2].call_id);
  assert.equal(last('calls').call_id, calls[2].call_id);
  await js('document.querySelector("tr[data-call-id] button").click()');
  await text('上游错误');
  assert.ok(await js(`document.querySelector('dialog').innerText.includes('未计价')`));
  assert.ok(await js('document.querySelector("dialog").open'));
  assert.equal(await js(`document.body.innerText.includes('PRIVATE_RAW_ERROR')`), false);
  await click('关闭');
  console.log('PASS: failure drilldown pins the same range and exact status; request ID search and safe details still work.');

  await click('平台概览'); await text('上次快照');
  await click('查看最新数据');
  await wait(`document.querySelector('main time')?.dateTime === '${gatewayReadAt}' &&
    !!document.querySelector('[aria-label="部门消耗 Top 3"] a')`, 'Latest reading and ledger loaded');
  assert.doesNotMatch(await js(`document.querySelector('main').innerText`), /上次快照/);
  assert.deepEqual([last('usage').from, last('usage').to], [bounds.from, gatewayReadAt]);
  await js('document.querySelector(".workspace-warning").click()');
  await text(calls[2].call_id);
  assert.deepEqual(last('calls'), {...bounds, to:gatewayReadAt, status:'failed', page:'1', page_size:'20'});
  console.log('PASS: returning rechecks the snapshot, preserves pinned links and moves drilldowns with the latest reading.');

  await navigate(`#/overview/usage?employeeId=${person.id}`);
  await hasChart(1);
  assert.deepEqual(await persons(), [person.id]);
  await click('查看调用日志');
  await text(calls[0].call_id);
  await text('USD 0.00000000000001');
  assert.equal(await js(`getComputedStyle(document.querySelector('tr[data-call-id] button')).fontWeight`), '400');
  await js('document.querySelector("tr[data-call-id] button").click()');
  await text('fixture-rate-v1');
  await text('USD 0.125'); await text('USD 0.875');
  await click('关闭');
  await click('返回用量详情'); await hasChart(1);
  assert.equal(last('usage/trend').employee_id, person.id);
  const focusedFilter = 'document.querySelector(`select[name="modelId"]`)';
  const filterGeometry = `Array.from(document.querySelectorAll('.workspace-filters :is(select, .workspace-segment button)'), node => {
    const {x,y,width,height} = node.getBoundingClientRect(); return [x,y,width,height];
  })`;
  const beforeFiltering = await js(`${focusedFilter}.focus(); window.previousFilter = ${focusedFilter}; ${filterGeometry}`);
  await select('modelId', slowModel);
  for (let n = 0; !held && n < 100; n++) await delay(10);
  assert.ok(held);
  assert.equal(await js(`${focusedFilter} === window.previousFilter && document.activeElement === window.previousFilter`), true,
    'Updating a report keeps the filter instance and keyboard focus');
  assert.deepEqual(await js(filterGeometry), beforeFiltering);
  assert.deepEqual(await persons(), [], 'Pending filters must not show the previous result');
  await select('modelId', model);
  await hasChart(1);
  const modelResultHash = await js('location.hash');
  const [activePeriod, beforeMenuClicks] = [await period(), queries.length];
  await click(activePeriod); await click(activePeriod);
  await click('用量详情'); await click('用量详情');
  await js('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
  assert.equal(await js('location.hash'), modelResultHash, 'The selected date and menu must preserve the current URL');
  assert.equal(queries.length, beforeMenuClicks, 'Repeated clicks must not start new reads');
  assert.deepEqual(await js(filterGeometry), beforeFiltering);
  held(json(401, {}));
  assert.deepEqual(await persons(), [person.id]);
  console.log('PASS: employee drilldown and back-to-usage links retain scope; changing the model ignores stale responses.');

  await navigate(`#/overview/usage?employeeId=${colleague.id}`);
  await hasChart(1);
  assert.equal(await selectedMetric(), '内部估算费用', 'A priced zero is still a known estimate');
  await click('数据表');
  assert.deepEqual(await distributionCells(), ['USD 0（0 次未计价）']);
  await click('关闭');
  await click('已派发请求数');
  await click('数据表');
  assert.deepEqual(await distributionCells(), ['1']);
  await click('关闭');
  console.log('PASS: a zero-priced employee call defaults to cost and can also be viewed as a request.');

  transferred = true;
  await win.loadURL(`${origin}/?transferred=1#/overview/usage?departmentId=${research.id}`);
  await hasChart(2);
  await wait(`!!document.querySelector('[name=employeeId] option[value="${colleague.id}"]')`, 'Roster loaded after transfer');
  assert.ok(await js(`!!document.querySelector('[name=employeeId] option[value="${person.id}"]')`),
    'A transferred employee must remain selectable for their historical department');
  await select('employeeId', person.id); await hasChart(1);
  assert.equal(last('usage/trend').department_id, research.id);
  assert.equal(last('usage/trend').employee_id, person.id);
  await select('departmentId', product.id);
  await wait(`document.querySelector('[name=departmentId]').value === '${product.id}'`, 'Department changed');
  assert.equal(await js('document.querySelector("[name=employeeId]").value'), person.id,
    'Changing historical department must preserve the independent employee filter');
  await wait(`document.querySelector('[aria-label="部门调用分析"]')?.innerText.includes('没有匹配')`,
    'Wait for the filtered trend as well as the empty summary');
  assert.equal(last('usage/trend').department_id, product.id);
  assert.equal(last('usage/trend').employee_id, person.id);
  console.log('PASS: historical department and employee filters remain independent after an employee transfer.');

  const reportText = () => js(`document.querySelector('main').innerText`);
  await navigate('#/overview/calls?status=stopped');
  await text('查询窗口内没有匹配的调用记录');
  assert.match(await reportText(), /共 0 条已采集记录/);
  coverageStatus = 'unavailable';
  await navigate('#/overview/calls?status=interrupted');
  await wait(`document.querySelector('[name=status]')?.value === 'interrupted' &&
    !!document.querySelector('[aria-label="调用记录"] .data-state:not(.data-state-loading)')`, 'Empty call response arrived');
  const unavailableCalls = await reportText();
  assert.match(unavailableCalls, /采集覆盖不可用/);
  assert.doesNotMatch(unavailableCalls, /共 0 条|暂无匹配|没有匹配/);
  assert.equal(await js(`!!document.querySelector('.usage-coverage')`), false);

  await navigate(`#/overview/usage?departmentId=${product.id}&employeeId=${person.id}`);
  await wait(`document.querySelectorAll('.usage-report .workspace-panel-body .data-state-unavailable').length >= 2
    && !!document.querySelector('[aria-label="部门调用分析"] small')`, 'Empty summaries and trend arrived');
  assert.doesNotMatch(await reportText(), /没有匹配|暂无匹配|已派发 0 次/);
  assert.match(await reportText(), /采集覆盖不可用/);
  assert.match(await js(`document.querySelector('[aria-label="消耗分布"] small').textContent`), /计价覆盖未知/);
  await click('调用次数排行');
  assert.doesNotMatch(await reportText(), /没有匹配/);
  console.log('PASS: an uncovered ledger window cannot claim zero calls or empty usage tables, trends or ranking.');

  coverageStatus = 'complete';
  deniedReport = '/api/admin/calls';
  await navigate('#/overview/calls?status=failed');
  await wait(`!!document.querySelector('[aria-label="调用记录"] .data-state:not(.data-state-loading)')`, 'Denied calls response arrived');
  assert.match(await reportText(), /无权限访问/);
  assert.doesNotMatch(await reportText(), /读取失败|重试|PRIVATE_RAW_ERROR/);
  deniedReport = 'department';
  await navigate('#/overview/usage?period=today');
  await hasChart(3);
  await wait(`!!document.querySelector('[aria-label="部门消耗排行"] .data-state')`, 'Denied department response arrived');
  assert.match(await js(`document.querySelector('[aria-label="部门消耗排行"]').innerText`), /无权限访问/);
  assert.deepEqual(await persons(), [colleague.id, person.id, other.id]);
  deniedReport = '/api/admin/usage/trend';
  await click('按模型');
  await wait(`!!document.querySelector('[aria-label="模型调用分析"] .data-state')`, 'Denied trend response arrived');
  assert.match(await js(`document.querySelector('[aria-label="模型调用分析"]').innerText`), /无权限访问/);
  assert.doesNotMatch(await reportText(), /已派发 3 次|PRIVATE_RAW_ERROR/);
  console.log('PASS: forbidden log, summary and trend requests are distinct from outages and retain independent authorized data.');
  deniedReport = undefined;
  coverageStatus = 'partial'; summaryUnknowns = true;
  await navigate('#/overview/usage?period=30d');
  await wait(`!!document.querySelector('[aria-label="部门消耗排行"] tr[data-group-id="${product.id}"]')`, 'Both partial summary tables loaded');
  assert.equal(await js(`!!document.querySelector('.usage-coverage')`), false, 'Usage footer metadata and coverage notice are removed');
  const tokenCells = (heading, id) => js(`(() => {
    const table = document.querySelector('[aria-label="${heading}"] table');
    const headers = [...table.tHead.rows[0].cells].map(cell => cell.textContent);
    const cells = [...table.querySelector('tr[data-group-id="${id}"]').cells];
    return ['已确认 Token', '已确认输入 Token', '已确认输出 Token'].map(label => cells[headers.indexOf(label)].textContent);
  })()`);
  assert.deepEqual(await tokenCells('个人消耗明细', person.id), ['未知', '未知', '未知']);
  assert.deepEqual(await tokenCells('个人消耗明细', colleague.id), ['0', '0', '0']);
  assert.deepEqual(await tokenCells('部门消耗排行', research.id), ['未知', '未知', '未知']);
  assert.deepEqual(await tokenCells('部门消耗排行', product.id), ['0', '0', '0']);
  console.log('PASS: both partial-coverage summary tables distinguish null totals/input/output from measured zero.');
  summaryUnknowns = false;

  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  holdDepartmentSummary = true;
  await navigate(`#/overview/usage?${new URLSearchParams({period:'30d', ...longWindow})}`);
  await hasChart(3);
  await wait(`document.querySelector('[aria-label="部门消耗排行"] [role=status]')?.innerText.includes('正在加载')`,
    'A delayed secondary summary must show progress independently');
  await click('数据表');
  assert.match(await spendCell(), /计价覆盖未知/);
  assert.deepEqual((await distributionCells()).slice(-2), ['USD 0.00000000000001（0 次未计价）', '—（1 次未计价）']);
  await click('关闭');
  await click('已派发请求数');
  await click('数据表');
  const counts = await distributionCells();
  assert.deepEqual(counts.slice(0, 2), ['未知', '未知']);
  assert.deepEqual(counts.slice(-2), ['2', '1']);
  await click('关闭');
  await click('内部估算费用');
  holdDepartmentSummary = false; releaseDepartmentSummary();
  await wait(`!!document.querySelector('[aria-label="部门消耗排行"] tbody')`, 'Department summary replaces progress');
  for (const width of [312, 375, 680, 768, 1024, 1093, 1366, 1930]) {
    await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width, height:815, deviceScaleFactor:1, mobile:false});
    const reading = label => js(`(() => {
      const value = [...document.querySelectorAll('.workspace-metrics dt')].find(el => el.innerText === ${JSON.stringify(label)}).nextElementSibling;
      const range = document.createRange();
      range.selectNodeContents(value);
      return {text:value.innerText, lines:new Set([...range.getClientRects()].map(r => r.bottom)).size,
        fits:value.scrollWidth <= value.clientWidth && document.documentElement.scrollWidth <= innerWidth};
    })()`);
    assert.deepEqual(await reading('内部估算费用'), {text:'USD 0.00000000000001', lines:1, fits:true}, `Keep the full cost on one line at ${width}px`);
    assert.deepEqual(await reading('已确认 Token'), {text:'1,234,567,890,123', lines:1, fits:true}, `Keep the full Token count on one line at ${width}px`);
  }
  console.log('PASS: precise usage cost and Token count fit without splitting digits or rounding.');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:300, height:480, deviceScaleFactor:1, mobile:false});
  const fitsNames = await js(`(() => {
    const field = document.querySelector('select[name=employeeId]');
    const context = document.createElement('canvas').getContext('2d');
    context.font = getComputedStyle(field).font;
    const labels = [...field.options].map(option => context.measureText(option.text).width);
    return field.clientWidth >= Math.max(...labels) + 32;
  })()`);
  assert.ok(fitsNames, 'At 125% zoom the employee selector must leave room for the distinguishing last character and arrow');
  const chartTitles = ['消耗分布', '部门调用分析'];
  for (const width of [1930, 390]) {
    await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width, height:815, deviceScaleFactor:1, mobile:false});
    for (const title of chartTitles) {
      const chart = `document.querySelector('section[aria-label="${title}"]')`;
      await js(`${chart}.querySelector('.usage-chart-data').click()`);
      const scrolled = await js(`(() => {
        const dialog = ${chart}.querySelector('dialog:modal');
        const close = dialog.querySelector('header button');
        const row = dialog.querySelector('tbody tr');
        let scroll = row.parentElement;
        while (scroll !== dialog && (!['auto', 'scroll'].includes(getComputedStyle(scroll).overflowY) ||
          scroll.scrollHeight <= scroll.clientHeight)) scroll = scroll.parentElement;
        scroll.scrollTop = 0;
        const before = row.getBoundingClientRect().top;
        const closeTop = close.getBoundingClientRect().top;
        scroll.scrollTop = scroll.scrollHeight;
        const box = close.getBoundingClientRect();
        return {rows: dialog.querySelectorAll('tbody tr').length,
          moved: before - row.getBoundingClientRect().top,
          closeDelta: Math.abs(closeTop - box.top),
          clickable: close.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))};
      })()`);
      assert.equal(scrolled.rows, 30, 'The dialog must contain a long, realistic table');
      assert.ok(scrolled.moved > 60, `${title} at ${width}px: the table should scroll through its rows: ${JSON.stringify(scrolled)}`);
      assert.ok(scrolled.closeDelta < 1 && scrolled.clickable,
        `${title} at ${width}px: Close must remain in place and clickable after scrolling: ${JSON.stringify(scrolled)}`);
      await js(`${chart}.querySelector('dialog:modal header button').click()`);
      await wait(`!${chart}.querySelector('dialog:modal')`, `${title}: Close dismisses the scrolled table`);
    }
  }
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  console.log('PASS: long data tables scroll without moving the Close row on desktop and at 390px.');

  await click('按模型');
  await wait(`document.querySelector('[aria-label="模型调用分析图例"] [aria-pressed]')?.textContent === ${JSON.stringify(model)}`, 'Model chart legends are ready');
  for (const width of [1930, 390]) {
    await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width, height:815, deviceScaleFactor:1, mobile:false});
    for (const title of ['消耗分布', '模型调用分析']) {
      const position = await js(`(() => {
        const chart = document.querySelector('section[aria-label="${title}"]');
        const legend = [...chart.querySelectorAll('[aria-label="${title}图例"] [aria-pressed]')].map(button => button.getBoundingClientRect());
        const table = chart.querySelector('.usage-chart-data').getBoundingClientRect();
        const center = (Math.min(...legend.map(box => box.left)) + Math.max(...legend.map(box => box.right))) / 2;
        return {gap:table.top - Math.max(...legend.map(box => box.bottom)), centerDelta:Math.abs(table.left + table.width / 2 - center)};
      })()`);
      assert.ok(position.gap > 0 && position.centerDelta < 1,
        `${title} at ${width}px: data-table button must be centered below the legend: ${JSON.stringify(position)}`);
    }
  }
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  console.log('PASS: each data-table button occupies its own centered row below the model legend on desktop and at 390px.');

  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390, height:815, deviceScaleFactor:1, mobile:false});
  await click('调用次数排行');
  const rankingRows = `document.querySelectorAll('[aria-label="调用次数排行"] tbody tr').length`;
  await wait(`${rankingRows} === 1`, 'One model ranks in the fixture');
  const modelRankLayout = await chartLayout();
  await click('按部门');
  await wait(`${rankingRows} === 2`, 'Two departments rank in the same window');
  assert.deepEqual(await chartLayout(), modelRankLayout, 'Changing the number of ranking rows must not move the report');
  await cdp.sendCommand('Emulation.clearDeviceMetricsOverride');
  console.log('PASS: different ranking row counts keep chart and table positions at 390px.');

  expireFrom = true;
  await navigate(`#/overview/calls?${new URLSearchParams({...bounds, employeeId:person.id})}`);
  await text('查询条件超界或无效');
  await click('使用最近 30 天'); await text(calls[0].call_id);
  assert.equal(await js(`!!document.querySelector('.usage-coverage')`), false, 'Call logs share the simplified footer');
  assert.equal(last('calls').employee_id, person.id);
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  assert.ok(await js('document.documentElement.scrollWidth === document.documentElement.clientWidth'));
  assert.ok(await js(`document.querySelector('[aria-label="AI 调用日志表格"]').tabIndex === 0`));
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:300, height:480, deviceScaleFactor:1, mobile:false});
  await js('document.querySelector("tr[data-call-id] button").click()');
  await text('fixture-rate-v1');
  const detail = await js(`(() => {
    const dialog = document.querySelector('dialog:modal');
    const fields = dialog.querySelector('dl');
    fields.scrollTop = fields.scrollHeight;
    dialog.scrollTop = dialog.scrollHeight;
    const close = dialog.querySelector('button');
    const box = close.getBoundingClientRect();
    const amount = [...fields.querySelectorAll('dd')].find(node => node.innerText.startsWith('USD'));
    const range = document.createRange();
    range.selectNodeContents(amount);
    return {closeVisible: close.contains(document.elementFromPoint(box.left + 5, box.top + 5)),
      lastFieldVisible: fields.lastElementChild.getBoundingClientRect().bottom <= dialog.getBoundingClientRect().bottom,
      amountLines: range.getClientRects().length};
  })()`);
  assert.deepEqual(detail, {closeVisible:true, lastFieldVisible:true, amountLines:1}, 'Request details must keep Close visible and the amount intact');
  await click('关闭');
  sameNames = true;
  expireFrom = false;
  coverageStatus = 'complete';
  await win.loadURL(`${origin}/?names=1#/overview/usage`);
  await wait(`!!document.querySelector('[name=employeeId] option[value="${twin.id}"]')`, 'Same-name roster loaded');
  const labels = name => js(`[...document.querySelector('[name=${name}]').options].map(option => option.textContent)`);
  assert.deepEqual(await labels('employeeId'), ['全体员工', `研发员工甲（${person.id}）`, colleague.name, other.name, `研发员工甲（${twin.id}）`]);
  const chooseByLabel = async (name, row) => {
    const label = `${row.name}（${row.id}）`;
    const option = await js(`[...document.querySelector('[name=${name}]').options].find(o => o.textContent === ${JSON.stringify(label)})?.value`);
    assert.equal(option, row.id);
    await select(name, option);
  };
  await chooseByLabel('employeeId', twin);
  await wait(`!!document.querySelector('tr[data-group-id="${twin.id}"]') && document.querySelectorAll('[aria-label="个人消耗明细"] tbody tr').length === 1`,
    'Only the chosen same-name employee should be returned');
  assert.equal(last('usage').employee_id, twin.id);
  assert.equal((await current()).employeeId, twin.id);
  assert.deepEqual(await persons(), [twin.id]);
  assert.deepEqual(await labels('departmentId'), ['全体部门', `研发部（${research.id}）`, product.name, `研发部（${twinDept.id}）`]);
  await chooseByLabel('departmentId', twinDept);
  await wait(`!!document.querySelector('[aria-label="部门消耗排行"] tr[data-group-id="${twinDept.id}"]') &&
    document.querySelector('[name=departmentId]').value === '${twinDept.id}'`, 'Same-name department selected');
  await hasChart(1);
  assert.equal(last('usage/trend').employee_id, twin.id);
  assert.equal(last('usage/trend').department_id, twinDept.id);
  assert.equal((await current()).departmentId, twinDept.id);
  assert.deepEqual(await labels('modelId'), ['全部模型', model, slowModel]);
  const checkNarrowSelection = async (employee, department) => {
    const reading = await js(`(() => {
      const filters = document.querySelector('[aria-label="用量查询筛选"]');
      const selected = ['employeeId', 'departmentId'].map(name => {
        const field = filters.querySelector('select[name=' + name + ']');
        const label = field.selectedOptions[0].textContent;
        const context = document.createElement('canvas').getContext('2d');
        context.font = getComputedStyle(field).font;
        const fits = context.measureText(label).width + 32 <= field.clientWidth;
        const visible = [...filters.querySelectorAll('small, output, [role=status]')].some(note =>
          note.getBoundingClientRect().width > 0 && note.innerText.includes(field.value) && note.scrollWidth <= note.clientWidth);
        return {value:field.value, label, readable:fits || visible};
      });
      return {width:innerWidth, fits:document.documentElement.scrollWidth <= innerWidth, selected};
    })()`);
    assert.deepEqual(reading, {width:300, fits:true, selected:[employee, department].map(({id, name}) =>
      ({value:id, label:`${name}（${id}）`, readable:true}))}, 'Both selected identities must remain readable on a narrow screen');
  };
  await checkNarrowSelection(twin, twinDept);
  await click('查看调用日志');
  await text(twinCall.call_id);
  await checkNarrowSelection(twin, twinDept);
  assert.deepEqual([last('calls').employee_id, last('calls').department_id], [twin.id, twinDept.id]);
  await chooseByLabel('employeeId', person);
  await text('查询窗口内没有匹配的调用记录');
  assert.deepEqual([last('calls').employee_id, last('calls').department_id], [person.id, twinDept.id]);
  await chooseByLabel('departmentId', research);
  await text(calls[0].call_id);
  await checkNarrowSelection(person, research);
  assert.deepEqual([last('calls').employee_id, last('calls').department_id], [person.id, research.id]);
  assert.deepEqual(await js(`[...document.querySelectorAll('tr[data-call-id]')].map(row => row.dataset.callId)`), [calls[0].call_id]);
  await click('重置筛选');
  await text(twinCall.call_id);
  assert.equal(last('calls').employee_id, undefined);
  assert.equal(last('calls').department_id, undefined);
  assert.equal(await js(`!!document.querySelector('.workspace-filters [role=status]')`), false);
  console.log('PASS: same-name report choices preserve distinct employees and departments through usage, log filtering and reset at 300px.');
  await navigate(`#/overview/usage?modelId=${encodeURIComponent(model)}`);
  await click('核对网关汇总'); await text('网关减账本');
  assert.deepEqual(last('usage/reconciliation'), {model_id:model});
  assert.deepEqual(await js(`[...document.querySelectorAll('[aria-label="独立对账"] tbody tr')].map(row => [...row.cells].map(cell => cell.innerText))`), [
    ['工作台账本', '3', '24', '1', 'USD 0.000028'], ['Magpie 汇总', '4', '31', '2', 'USD 0.125'], ['网关减账本', '1', '7', '1', '不相加'],
  ]);
  retired = true;
  await win.loadURL(`${origin}/?retired=1#/overview/usage`);
  await click('按模型');
  await wait(`document.querySelector('[aria-label="模型调用分析图例"] [aria-pressed]')?.textContent === 'model-a（已移除）'`,
    'A model removed from the catalog keeps its history under a retired label');
  retired = false;
  console.log('PASS: usage charts label history of models removed from the catalog.');
  cdp.detach();
  signedIn = false;
  await navigate('#/overview/calls?status=failed');
  await text('管理会话已过期');
  console.log('PASS: expired windows recover, footer metadata stays hidden, log table scrolls locally, and current 401 clears the session.');
};
