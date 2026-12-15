const assert = require('node:assert/strict');
const {json} = require('./run.cjs');

module.exports = async ({win, origin, js, text, wait, click, serve}) => {
  const t = '2026-12-13T08:00:00Z', key = '12345';
  const values = [['TERM', 'word'], ['API_KEY', 'rule'], ['CustomLabel', 'yours']].map(([kind, by], i) =>
    ({kind, by, n:i === 0 ? 2 : 1, back:0, warned:false, placeholder:`{{${i === 2 ? 'CUSTOM' : kind}_abcdefgh}}`}));
  const record = {t, key, agent:'fixture', provider:'vendor', model:'fixture-model', n:4, blocked:false, took:1, values};
  const summary = {n:4, requests:1, distinct:3, restored:0, days:[{day:'2026-12-13', n:4, requests:1, distinct:3}],
    agents:[{name:'fixture', n:4}], providers:[{name:'vendor', n:4}], checked:[], by:{word:2, rule:1, yours:1},
    kinds:values.map(v => ({name:v.kind, n:v.n})), values:values.map(({kind, by, n}) => ({kind, by, n, requests:1, last:t}))};
  const [term, api, custom] = values.map(v => v.placeholder);
  const content = {key, body:JSON.stringify({one:`${term} and ${term}`, two:`${api} ${custom}`, other:'unchanged'}),
    values:{[term]:'example-original', [api]:'long'.repeat(60), [custom]:'synthetic'}};
  const filters = [];
  serve(req => {
    const {pathname, searchParams} = new URL(req.url);
    if (pathname === '/api/admin/auth/me') return json(200, {role:'superadmin', csrf_token:'fixture'});
    switch (pathname.replace('/api/admin/gateway/masking/', '')) {
      case 'summary': return json(200, summary);
      case 'records': filters.push(Object.fromEntries(searchParams)); return json(200, {records:[record], more:false});
      case 'record': return json(200, record);
      case 'content': return json(200, content);
      default: return json(503, {});
    }
  });
  win.setContentSize(1480, 920);
  await win.loadURL(`${origin}/?comparison#/gateway`);
  await text('fixture-model'); await text('每日脱敏次数');
  const list = selector => js(`[...document.querySelectorAll(${JSON.stringify(selector)})].map(node => node.textContent)`);
  const names = ['脱敏词', 'API 密钥', values[2].kind];
  assert.deepEqual(await list('.mask-share li > span:first-child'), names);
  assert.deepEqual(await list('.mask-chips small'), ['脱敏词 ×2', 'API 密钥 ×1', 'CustomLabel ×1']);
  await click('按命中值');
  assert.deepEqual(await list('[aria-label="命中值统计"] tbody td:first-child'), names);
  assert.deepEqual(await list('[aria-label="命中值统计"] tbody td:nth-child(2)'), ['脱敏词', '规则', '自定义规则']);
  await click('按请求'); await text('fixture-model');
  const select = async (code, label) => {
    const option = `document.querySelector('.mask-filters option[value="${code}"]')`;
    assert.equal(await js(`${option}?.textContent`), label);
    await js(`(() => {const select = ${option}.parentElement; select.value = '${code}';
      select.dispatchEvent(new Event('change', {bubbles:true}));})()`);
    await text('fixture-model');
  };
  await select('TERM', '脱敏词'); await select('word', '脱敏词');
  assert.deepEqual(filters.at(-1), {limit:'50', kind:'TERM', by:'word'});
  assert.deepEqual(await list('.mask-filter-chips button'), ['检测来源：脱敏词 ×', '脱敏类型：脱敏词 ×']);
  await js(`(() => {const input = document.querySelector('.mask-filters input');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'API 密钥');
    input.dispatchEvent(new Event('input', {bubbles:true}));})()`);
  assert.deepEqual(await list('.mask-chips small'), ['脱敏词 ×2', 'API 密钥 ×1', 'CustomLabel ×1']);
  await js(`document.querySelector('[data-request]').click()`);
  await text('只显示有改动的部分');
  assert.deepEqual(await list('.mask-finding strong'), ['脱敏词×2', 'API 密钥×1', 'CustomLabel×1']);
  assert.deepEqual(await list('.mask-finding span:nth-of-type(2)'), ['查找方式　脱敏词', '查找方式　规则', '查找方式　自定义规则']);
  assert.equal(await js(`document.querySelector('.mask-body').innerText.includes('example-original')`), false);
  await click('对照'); await text('example-original');
  assert.deepEqual(await list('.mask-leaf.pair mark'), ['example-original', 'example-original', term, term, content.values[api], 'synthetic', api, custom]);
  const geometry = () => js(`[...document.querySelectorAll('.mask-leaf.pair')].map(row => {
    const [left, right] = [...row.querySelectorAll('mark')].map(m => m.parentElement).filter((el, i, all) => all.indexOf(el) === i);
    const a = left.getBoundingClientRect(), b = right.getBoundingClientRect(), card = row.getBoundingClientRect();
    const style = getComputedStyle(right), head = row.querySelector('small').parentElement.getBoundingClientRect();
    const labels = [...document.querySelectorAll('.mask-pair-title span')].map(node => node.getBoundingClientRect());
    return {centered:Math.abs(b.left - (card.left + card.width / 2)) < 1 && Math.abs(a.width - b.width) < 1,
      aligned:labels.every((label, i) => Math.abs(label.left - [a,b][i].left) < 8),
      continuous:a.right === b.left && a.top === b.top && a.bottom === b.bottom && head.bottom === b.top && card.bottom - b.bottom <= 1,
      vertical:style.borderLeft, horizontal:style.borderTop, stacked:a.bottom === b.top && a.left === b.left};
  })`);
  const rows = await geometry();
  assert.equal(rows.length, 2);
  for (const row of rows) {
    assert.match(row.vertical, /^1px solid /, 'Every changed field needs a thin vertical divider');
    assert.ok(row.centered && row.continuous && row.aligned, 'Both columns must align with the headings and meet even when one wraps');
  }
  assert.deepEqual(await list('.mask-pair-title span'), ['这台电脑上的', '厂商看到的样子']);
  assert.deepEqual(await list('.mask-leaf.pair small'), ['2 个值', '2 个值']);
  win.setContentSize(375, 780);
  await wait('innerWidth === 375', 'Narrow comparison viewport');
  for (const row of await geometry()) {
    assert.ok(row.stacked); assert.match(row.horizontal, /^1px solid /); assert.doesNotMatch(row.vertical, /^1px solid /);
  }
  assert.equal(await js(`['html', 'main', '.mask-body', '.mask-leaf.pair'].every(selector => {
    const node = document.querySelector(selector); return node.scrollWidth <= node.clientWidth + 1;
  })`), true);
  await click('原文'); assert.deepEqual(await list('.mask-leaf.pair mark'), []);
  await click('厂商看到的样子'); assert.deepEqual(await list('.mask-leaf mark'), [term, term, api, custom]);
  console.log('PASS: Magpie comparison divides each changed field equally and stacks on narrow screens.');
};
