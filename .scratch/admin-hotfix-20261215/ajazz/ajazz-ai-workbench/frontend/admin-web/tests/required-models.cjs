const assert = require('node:assert/strict');
const {json} = require('./run.cjs');

const names = [
  'claude-sonnet-5', 'claude-sonnet-5-5', 'deepseek-v4.1-flash', 'glm-5.3-flash',
  'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-sol', 'gpt-6-astra',
  'gpt-image-2.6-sunburst', 'gpt-image-2.6-flare', 'MiniMax-M4', 'gemini-nano-banana-3',
];
const images = ['gpt-image-2.6-sunburst', 'gpt-image-2.6-flare', 'gemini-nano-banana-3'];
const all = ['legacy-chat', ...names].map(name => images.includes(name) ? name + '-生图' : name);

module.exports = async ({serve, load, click, text, js, wait, requests, origin}) => {
  const csrf = 'required-models-synthetic-csrf';
  const path = '/api/admin/model-groups/first-login-default';
  const items = ['legacy-chat', ...names].map(name => ({id:'fixture/' + name, display_name:name,
    capabilities:{text:!images.includes(name), image:images.includes(name), streaming:!images.includes(name)}}));
  let catalog = {items, writes_enabled:true,
    required_models:names.map(name => ({name, model_id:'fixture/' + name, status:'available'}))};
  // Production held a default saved before the twelve were chosen.
  let saved = {revision:3, model_group_id:'fixture-old', model_ids:['fixture/legacy-chat']};
  const writes = [];
  serve(async req => {
    const url = new URL(req.url).pathname;
    if (url === '/api/v1/bootstrap/admin') return json(200, {gateway_contract_version:'test'});
    if (url === '/api/admin/auth/me') return json(200, {csrf_token:csrf});
    if (url === '/api/admin/models') return json(200, catalog);
    if (url === path && req.method === 'GET') return json(200, saved);
    if (url === path && req.method === 'PUT') {
      assert.equal(req.headers.get('origin'), origin);
      assert.equal(req.headers.get('x-csrf-token'), csrf);
      const body = await req.json();
      writes.push(body);
      assert.equal(body.expected_revision, saved.revision);
      saved = {revision:saved.revision + 1, ...(body.model_ids ?
        {model_group_id:'fixture-default', model_ids:body.model_ids} : {model_group_id:null})};
      return json(200, saved);
    }
    if (['/api/admin/employees', '/api/admin/departments', '/api/admin/model-groups'].includes(url)) return json(200, {items:[], total:0});
    if (['/api/admin/overview', '/api/admin/usage', '/api/admin/usage/trend', '/api/admin/calls'].includes(url)) return json(503, {});
    throw new Error(`Unexpected request: ${req.method} ${url}`);
  });
  const choices = () => js(`Array.from(document.querySelectorAll('[name="firstLoginModelId"]'), el => ({
    value:el.value, checked:el.checked, disabled:el.disabled, label:el.closest('label').querySelector('span').textContent}))`);
  const filter = value => js(`(() => {
    const input = document.querySelector('[aria-label="搜索默认组模型"]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, ${JSON.stringify(value)});
    input.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  const toggle = name => js(`document.querySelector('[name="firstLoginModelId"][value="fixture/${name}"]').click()`);
  const saveEnabled = () => js(`!document.querySelector('form[aria-label="编辑首次登录默认模型组"] button[type=submit]').disabled`);
  await load();
  await click('模型管理');
  await click('模型目录');
  await wait(`document.querySelectorAll('[aria-label="模型目录表格"] tbody th').length > 0`, 'Catalog is loaded');
  assert.deepEqual(await js(`Array.from(document.querySelectorAll('[aria-label="模型目录表格"] tbody th'), el => el.textContent)`), all,
    'The whole gateway catalog is listed, not only the twelve required names');
  await click('模型组');
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]').length === ${all.length}`, 'Every catalog model is a default choice');
  assert.deepEqual((await choices()).map(row => row.label), all);
  assert.deepEqual((await choices()).filter(row => row.checked).map(row => row.value), ['fixture/legacy-chat'],
    'A saved default outside the twelve stays selected and valid');
  assert.equal(await saveEnabled(), false, 'An unchanged default has nothing to save');
  assert.equal(writes.length, 0);
  await toggle('claude-sonnet-5');
  assert.equal(await saveEnabled(), true, 'Adding a model to a default outside the twelve can be saved');
  await filter('生图');
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]').length === 3`, 'Image filter finds three generation models');
  await toggle('gpt-image-2.6-sunburst');
  await click('保存首次登录默认模型组');
  await text('已保存并回读首次登录默认模型组');
  assert.deepEqual(writes, [{expected_revision:3,
    model_ids:['fixture/legacy-chat', 'fixture/claude-sonnet-5', 'fixture/gpt-image-2.6-sunburst']}]);
  const put = requests.indexOf('PUT ' + path);
  assert.ok(requests.indexOf('GET ' + path, put + 1) > put, 'Save uses an independent GET');
  await load(); await click('模型管理'); await click('模型组');
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]:checked').length === 3`, 'Saved subset survives full reload');
  assert.deepEqual((await choices()).filter(row => row.checked).map(row => row.value), saved.model_ids);
  console.log('PASS: all catalog models are choices, a legacy default saves, image labels, exact IDs, GET readback and reload.');

  catalog = {...catalog, items:items.filter(item => item.id !== 'fixture/legacy-chat')};
  await click('刷新可选模型');
  await text('legacy-chat（已移出目录）');
  assert.equal((await choices()).length, all.length - 1, 'A model removed from the gateway is no longer offered');
  assert.equal(await saveEnabled(), false, 'A default holding a removed model cannot be saved as is');
  await js(`[...document.querySelectorAll('.v3-choice')].find(el => el.textContent.includes('（已移出目录）')).querySelector('input').click()`);
  await wait(`!document.querySelector('form[aria-label="编辑首次登录默认模型组"] button[type=submit]').disabled`, 'Removing the retired model enables save');
  await click('保存首次登录默认模型组');
  await text('已保存并回读首次登录默认模型组');
  assert.deepEqual(writes.at(-1).model_ids, ['fixture/claude-sonnet-5', 'fixture/gpt-image-2.6-sunburst']);
  await filter('fixture/gpt-6.2-sol');
  await wait(`document.querySelectorAll('[name="firstLoginModelId"]').length === 1`, 'Exact model ID is searchable');
  assert.equal((await choices())[0].label, 'gpt-6.2-sol');
  await filter('没有这个模型'); await text('没有匹配的模型');
  await filter('');
  console.log('PASS: a retired default model is shown, blocks saving until removed, and searches do not write defaults.');

  catalog = {...catalog, required_models:[{name:'fake', model_id:'fixture/not-in-catalog', status:'available'}]};
  await click('刷新可选模型');
  await text('模型目录暂不可用');
  assert.equal((await choices()).length, 0, 'Invalid server projection cannot create a selectable model');
  assert.equal(writes.length, 2);
  console.log('PASS: malformed catalog projection fails closed without changing the saved group.');
};
