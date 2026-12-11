const assert = require('node:assert/strict');
const { json, delay } = require('./run.cjs');

const bounds = {from:'2026-12-05T00:00:00+08:00', to:'2026-12-11T08:00:00Z'};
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
  input_tokens:tokens, output_tokens:0, total_tokens:tokens, usage_status:'confirmed', raw_error:'PRIVATE_RAW_ERROR',
  cost_usd:id.startsWith('90') ? '0.00000000000001' : id.startsWith('3c') ? '0.00000000000000' : null,
  price_version:id.startsWith('2f') ? null : 'fixture-rate-v1',
}));
const sum = rows => rows.reduce((total, row) => total + row.total_tokens, 0);
const pricing = rows => ({
  cost_usd:rows.some(row => row.cost_usd === calls[0].cost_usd) ? calls[0].cost_usd :
    rows.some(row => row.cost_usd === calls[1].cost_usd) ? calls[1].cost_usd : null,
  unpriced_calls:rows.filter(row => row.cost_usd === null).length,
});

module.exports = async ({ win, origin, serve, js, click, fill, text, wait }) => {
  const queries = [];
  let signedIn = true, held, coverageStatus = 'complete', expireFrom = false;
  let gatewayReadAt = bounds.to;
  const metrics = {calls:3, errors:1, input_tokens:1040, output_tokens:0};
  serve(req => {
    const { pathname, searchParams: params } = new URL(req.url);
    if (!signedIn) return json(401, {});
    if (pathname === '/api/admin/auth/me') return json(200, {csrf_token:'test-session', role:'admin'});
    if (pathname === '/api/admin/departments') return json(200, {items:[research, product]});
    if (pathname === '/api/admin/employees') return json(200, {items:[person, colleague, other], total:3});
    if (pathname === '/api/admin/models') return json(200, {writes_enabled:false, items:[model, slowModel].map(id => ({
      id, display_name:id, capabilities:{text:true, image:false, streaming:true},
    }))});
    const query = Object.fromEntries(params);
    queries.push({pathname, query});
    if (pathname === '/api/admin/overview') {
      return json(200, {state:'available', scope:'dedicated', read_at:gatewayReadAt,
        since:bounds.from, period:query.period, bucket:'day', metrics, series:[{...metrics, time:bounds.from, cost_usd:0.00516}],
        quality:{success_percent:66.67}, pricing:{currency:'USD', cost_usd:0.00516, unpriced_calls:1},
      });
    }
    if (expireFrom && query.from) return json(422, {error:{code:'invalid_window'}});
    if (query.model_id === slowModel) return new Promise(resolve => { held = resolve; });
    const rows = calls.filter(row => (!query.employee_id || query.employee_id === row.employee_id)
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
      return json(200, {...meta, bucket:query.bucket,
        points:[{time, input_tokens:sum(rows), output_tokens:0}],
        totals:{dispatched_calls:rows.length, successful_calls:rows.filter(row => row.status === 'completed').length,
          confirmed_tokens:sum(rows), pending_usage_calls:0, ...pricing(rows)},
        analysis:query.dimension ? {
          series:groups.map(({id, name, matching}) => ({id, name, dispatched_calls:matching.length})),
          points:[{time, values:groups.map(({id, matching}) => ({
            series_id:id, dispatched_calls:matching.length, ...pricing(matching),
          }))}],
        } : undefined,
      });
    }
    let items = rows;
    if (pathname === '/api/admin/usage') {
      const groupBy = query.group_by;
      const key = `${groupBy}_id`;
      items = [...new Set(rows.map(row => row[key]))].map(group_id => {
        const matching = rows.filter(row => row[key] === group_id);
        return {group_id, group_name:matching[0][`${groupBy}_name`], dispatched_calls:matching.length,
          successful_calls:matching.length, abnormal_calls:0, pending_usage_calls:0, confirmed_tokens:sum(matching),
          confirmed_input_tokens:sum(matching), confirmed_output_tokens:0, ...pricing(matching)};
      });
      if (query.sort === 'confirmed_tokens') items.sort((a, b) => b.confirmed_tokens - a.confirmed_tokens);
    } else assert.equal(pathname, '/api/admin/calls');
    const page = Number(query.page), page_size = Number(query.page_size);
    return json(200, {...meta, group_by:query.group_by, items:items.slice((page - 1) * page_size, page * page_size),
      total:items.length, page, page_size});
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
  const hasChart = count => wait(`document.querySelector('[aria-label="模型调用分析"] small')?.textContent === '已派发 ${count} 次'
    && !!document.querySelector('[aria-label="模型调用分析"] .usage-plot svg')`, `Expected ${count} dispatches in model analysis`);
  await win.loadURL(`${origin}/#/overview`);
  await text('研发部');
  await click('今天'); await text('研发部');
  await click('近 7 天'); await text('研发部');
  await js(`document.querySelector('[aria-label="部门消耗 Top 3"] a').click()`);
  await hasChart(2);
  assert.deepEqual(await js(`[...document.querySelectorAll('.usage-report section[aria-label]')].map(node => node.getAttribute('aria-label')).slice(1, 4)`),
    ['消耗分布', '模型调用分析', '个人消耗明细']);
  await text('USD 0.00000000000001');
  assert.ok(await js(`document.querySelector('tr[data-group-id="${colleague.id}"]').innerText.includes('USD 0')`));
  assert.equal(await period(), '近 7 天');
  assert.deepEqual(await current(), {period:'7d', ...bounds, departmentId:research.id});
  assert.equal(last('usage/trend').department_id, research.id);
  assert.equal(last('usage/trend').from, bounds.from);
  assert.equal(last('usage/trend').to, bounds.to);
  await wait('document.querySelectorAll("[name=employeeId] option").length === 3', 'Department roster loaded');
  assert.deepEqual(await js('[...document.querySelector("[name=employeeId]").options].map(option => option.textContent)'),
    ['全体员工', person.name, colleague.name]);
  assert.ok(await js(`new Set([...document.querySelectorAll('.workspace-filters .workspace-segment, .workspace-filters select')]
    .map(control => Math.round(control.getBoundingClientRect().top / 5))).size === 1`));
  console.log('PASS: the 7-day research link applies exact dates and department, and the desktop filters fit in one row.');

  await select('employeeId', person.id);
  await hasChart(1);
  assert.deepEqual(await persons(), [person.id]);
  assert.equal(last('usage/trend').employee_id, person.id);
  await click('面积图');
  assert.ok(await js(`!!document.querySelector('[aria-label="消耗分布"] svg circle')`));
  await click('柱状图');
  assert.ok(await js(`!!document.querySelector('[aria-label="消耗分布"] svg rect')`));
  await js(`document.querySelector('[aria-label="消耗分布"] .usage-plot').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight', bubbles:true}))`);
  await text('2026-12-11 00:00 UTC');
  await click('数据表');
  assert.ok(await js(`document.querySelector('[aria-label="消耗分布"] dialog[open] tbody').textContent.includes('USD 0.00000000000001')`));
  await click('关闭');
  await click('按部门'); await text('部门调用分析');
  await click('调用次数排行');
  await wait(`document.querySelector('[aria-label="调用次数排行"] tbody')?.textContent.includes('研发部')`, 'Department rank uses the filtered dispatches');
  assert.equal(last('usage/trend').dimension, 'department');
  await click('调用次数分布');
  await wait(`!!document.querySelector('[aria-label="部门调用分析"] .usage-plot svg rect')`, 'Department dispatch bars');
  gatewayReadAt = '2026-12-11T08:10:00Z';
  await click('平台概览'); await text('研发部');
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
  await text('当前可见系列暂无已计价金额。');
  assert.deepEqual(await persons(), [other.id]);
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

  await navigate(`#/overview/usage?employeeId=${person.id}`);
  await hasChart(1);
  assert.deepEqual(await persons(), [person.id]);
  await click('查看调用日志');
  await text(calls[0].call_id);
  await text('USD 0.00000000000001');
  await js('document.querySelector("tr[data-call-id] button").click()');
  await text('fixture-rate-v1');
  await click('关闭');
  await click('返回用量详情'); await hasChart(1);
  assert.equal(last('usage/trend').employee_id, person.id);
  await select('modelId', slowModel);
  for (let n = 0; !held && n < 100; n++) await delay(10);
  assert.ok(held);
  await select('modelId', model);
  await hasChart(1);
  held(json(401, {}));
  assert.deepEqual(await persons(), [person.id]);
  console.log('PASS: old roster links and back-to-usage links retain scope; changing the model ignores stale responses.');

  coverageStatus = 'partial';
  expireFrom = true;
  await navigate(`#/overview/calls?${new URLSearchParams({...bounds, employeeId:person.id})}`);
  await text('查询条件超界或无效');
  await click('使用最近 30 天'); await text('部分覆盖');
  assert.equal(last('calls').employee_id, person.id);
  const cdp = win.webContents.debugger;
  cdp.attach('1.3');
  await cdp.sendCommand('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:false});
  assert.ok(await js('document.documentElement.scrollWidth === document.documentElement.clientWidth'));
  assert.ok(await js(`document.querySelector('[aria-label="AI 调用日志表格"]').tabIndex === 0`));
  cdp.detach();
  signedIn = false;
  await navigate('#/overview/calls?status=failed');
  await text('管理会话已过期');
  console.log('PASS: expired windows recover, partial coverage remains visible, log table scrolls locally, and current 401 clears the session.');
};
