const {test} = require('node:test');
const assert = require('node:assert/strict');
const {createServer} = require('node:http');
const {once} = require('node:events');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const {Workbench} = require('../workbench.cjs');
const {trustedOrigin, readProfile, browserCode, request} = require('../auth.cjs');

const profile = {workspace_id:'32e58118-a057-4823-8dc9-ac4ca25787fd', display_name:'测试员工', skills:[{name:'draft', content:'# 草稿\n\n保留完整内容。\n'}]};

test('refuses implicit, insecure and ambiguous API destinations', () => {
  for (const origin of [undefined, '', 'http://example.com', 'https://x@y', 'https://api.example/path', 'https://api.example/#fragment', 'file:///tmp/x']) assert.throws(() => trustedOrigin(origin));
  assert.equal(trustedOrigin('https://api.example/'), 'https://api.example');
});

test('rejects invalid workspace IDs and malformed or unsafe skills before launch', () => {
  for (const override of [{workspace_id:'../../shared'}, {display_name:null}, {skills:[{name:'valid'}]}, {skills:[{name:'../bad',content:'x'}]}]) assert.throws(() => readProfile({...profile, ...override}));
});

test('authenticated API requests do not follow service redirects', async t => {
  let followed=false;
  const server=createServer((req,res)=>{
    if (req.url==='/me') res.writeHead(307,{location:'/elsewhere'}).end();
    else {followed=true; res.end('{}');}
  });
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  t.after(()=>{server.close();server.closeAllConnections();});
  await assert.rejects(request('http://127.0.0.1:'+server.address().port,'/me',{token:'test-only'}));
  assert.equal(followed,false);
});

test('callback expires and stops listening without a valid browser response', async () => {
  let address;
  await assert.rejects(browserCode('https://api.example', async url => {address='http://127.0.0.1:'+new URL(url).searchParams.get('port')+'/callback';}, 60));
  assert.ok(address);
  await assert.rejects(fetch(address));
});

test('PKCE login is separate from native launch; logout and account changes cannot race a live workspace', async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'workbench-desktop-'));
  const script = path.join(dir, 'native.sh');
  const marker = path.join(dir, 'native.active');
  fs.writeFileSync(script, '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\nprintf "%s" "$1" > id\nenv > env\ncat > payload\ntouch ready\nn=0; while [ ! -e release ] && [ "$n" -lt 300 ]; do sleep .05; n=$((n+1)); done\n', {mode:0o700});
  t.after(() => fs.rmSync(dir, {recursive:true, force:true}));
  let challenge, exchange, logoutAuth, meAuth, me = profile, starts = 0;
  const token = 'test-session-memory-only';
  const api = createServer(async (req, res) => {
    const url = new URL(req.url,'http://localhost');
    if (url.pathname === '/auth/start') {
      starts++;
      challenge = url.searchParams.get('code_challenge');
      const cb = new URL('http://127.0.0.1:'+url.searchParams.get('port')+'/callback');
      cb.searchParams.set('state', url.searchParams.get('state'));
      cb.searchParams.set('code', 'one-time-code');
      res.writeHead(302, {location:cb.href}).end();
    } else if (req.url === '/auth/exchange' && req.method === 'POST') {
      let raw=''; for await (const chunk of req) raw+=chunk;
      exchange = JSON.parse(raw); res.end(JSON.stringify({access_token:token,expires_in:300}));
    } else if (req.url === '/me' && req.method === 'GET') {
      meAuth=req.headers.authorization; res.end(JSON.stringify(me));
    } else if (req.url === '/model/v1/session' && req.method === 'POST') {
      assert.equal(req.headers.authorization,`Bearer ${token}`);
      res.setHeader('Content-Type','application/json');
      res.end(JSON.stringify({workspace_id:profile.workspace_id,models:['alpha','beta'],model:'beta',access_token:'M'.repeat(43),expires_in:120}));
    } else if (req.url === '/auth/logout' && req.method === 'POST') {
      logoutAuth=req.headers.authorization; res.writeHead(503).end();
    } else res.writeHead(404).end();
  });
  api.listen(0,'127.0.0.1'); await once(api, 'listening');
  t.after(() => {api.close(); api.closeAllConnections();});
  const options = {origin:`http://127.0.0.1:${api.address().port}`, script, marker, openBrowser:async url => {
    const start = await fetch(url,{redirect:'manual'});
    const correct = start.headers.get('location');
    const wrong = new URL(correct); wrong.searchParams.set('state','impostor');
    assert.equal((await fetch(wrong)).ok,false);
    assert.equal((await fetch(correct)).ok,true);
  }};
  const app = new Workbench(options);
  await assert.rejects(app.enter());
  await app.login();
  assert.equal(exchange.code, 'one-time-code');
  assert.equal(createHash('sha256').update(exchange.code_verifier).digest('base64url'),challenge);
  assert.equal(meAuth, `Bearer ${token}`);
  assert.ok(!JSON.stringify(app.status()).includes(token));
  assert.equal(fs.existsSync(marker),false);
  me = {...profile,workspace_id:'47e1ce3d-76c6-414d-b413-5245ce14ed60'};
  await assert.rejects(app.enter());
  me = profile;
  assert.equal(app.status().displayName,'');
  await app.login();
  await app.enter();
  t.after(() => {if (fs.existsSync(dir)) fs.writeFileSync(path.join(dir,'release'),'');});
  await assert.rejects(app.enter()); await assert.rejects(app.login()); await assert.rejects(app.logout());
  const restartedShell = new Workbench(options);
  await assert.rejects(restartedShell.login());
  for(let i=0;i<500 && !fs.existsSync(path.join(dir,'ready'));i++) await delay(20);
  const payload=JSON.parse(fs.readFileSync(path.join(dir,'payload')));
  assert.deepEqual(payload.profile,profile);
  assert.equal(payload.modelSession.model,'beta');
  assert.equal(payload.modelSession.access_token,'M'.repeat(43));
  assert.deepEqual(payload.modelSession.models,['alpha','beta']);
  assert.ok(!JSON.stringify(payload).includes(token));
  assert.equal(fs.readFileSync(path.join(dir,'id'),'utf8'),profile.workspace_id);
  assert.ok(!fs.readFileSync(path.join(dir,'env'),'utf8').includes(token));
  fs.writeFileSync(path.join(dir,'release'),'');
  for(let i=0;i<100 && fs.existsSync(marker);i++) await delay(10);
  assert.equal(fs.existsSync(marker),false);
  const result=await app.logout(); assert.equal(result.revoked,false);
  assert.equal(logoutAuth, `Bearer ${token}`); await assert.rejects(app.enter());
  assert.equal(starts,2);

  // A child that exits immediately after login must release its lease and allow a fresh login.
  fs.writeFileSync(script, '#!/bin/sh\n/bin/cat >/dev/null\nexit 7\n');
  logoutAuth = undefined;
  await assert.rejects(app.runEmployeeSession(), /工作台未正常退出/);
  assert.equal(logoutAuth, `Bearer ${token}`);
  assert.equal(app.status().locked, false);
  assert.equal(app.status().displayName, '');
  fs.writeFileSync(script, '#!/bin/sh\n/bin/cat >/dev/null\n');
  await app.runEmployeeSession();
  assert.equal(starts, 4);
  assert.equal(app.status().locked, false);
});
