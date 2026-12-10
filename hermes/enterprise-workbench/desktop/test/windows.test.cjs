const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {prepareEmployee}=require('../windows.cjs');
test('each scan opens a private window with a fresh profile, even with a previous login still open',async t=>{
  const {openPrivateLogin}=require('../windows.cjs');
  const {EventEmitter}=require('node:events');
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'wb-login-'));
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  const profiles=[];
  const url='https://work.example/api/workbench/auth/authorize?state=abc&code_challenge=def';
  const signal=new AbortController();
  function launch(exe,args,options) {
    assert.equal(options.stdio,'ignore');
    assert.ok(args.includes('--inprivate'));
    assert.equal(args.at(-1),url);
    profiles.push(args.find(arg=>arg.startsWith('--user-data-dir=')));
    const child=new EventEmitter();
    child.kill=()=>child.emit('close');
    process.nextTick(()=>child.emit('spawn'));
    return child;
  }
  for(let i=0;i<2;i++) await openPrivateLogin(url,root,signal.signal,[[process.execPath,'--inprivate']],launch);
  assert.equal(new Set(profiles).size,2);
  await assert.rejects(openPrivateLogin(url,root,signal.signal,[]),/Edge/);
  signal.abort();
});
test('a launch failure identifies the failed stage without exposing child process input',()=>{
  const {launchFailureMessage}=require('../windows.cjs');
  const {UserError}=require('../auth.cjs');
  const error=Object.assign(Error('sensitive subprocess arguments'),{code:'AJAZZ_GATEWAY_TIMEOUT'});
  assert.match(launchFailureMessage('gateway',error),/本机网关.*超时/);
  assert.match(launchFailureMessage('gateway',{code:'AJAZZ_GATEWAY_OCCUPIED'}),/工作区.*占用/);
  assert.match(launchFailureMessage('desktop',error),/窗口/);
  assert.doesNotMatch(launchFailureMessage('profile',error),/sensitive/);
  assert.equal(launchFailureMessage('identity',new UserError('请重新登录。')),'请重新登录。');
});
const wid='32e58118-a057-4823-8dc9-ac4ca25787fd';
test('packaged employee bootstrap separates account files from secrets and rejects foreign origins',t=>{
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'员工 测试-')); t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  const envelope={origin:'https://company.invalid',profile:{workspace_id:wid,display_name:'employee',skills:[{name:'brief',content:'hello'}]},modelSession:{model:'test',models:['test'],access_token:'K'.repeat(43),expires_in:120}};
  assert.throws(()=>prepareEmployee(root,{...envelope,origin:'https://other.invalid'},envelope.origin,wid));
  const boot=prepareEmployee(root,envelope,envelope.origin,wid);
  assert.equal(boot.gatewayEnv.WORKBENCH_INFERENCE_KEY,'K'.repeat(43));
  assert.equal(boot.env.WORKBENCH_INFERENCE_KEY,undefined);
  assert.ok(!JSON.stringify(boot.policy).includes('K'.repeat(43)));
  assert.equal(fs.readFileSync(path.join(boot.skills,'brief','SKILL.md'),'utf8'),'hello');
  assert.ok(boot.env.HERMES_HOME.startsWith(path.join(root,'workspaces',wid)));
  for (const key of ['APPDATA','LOCALAPPDATA']) {
    assert.ok(boot.env[key]?.startsWith(boot.base + path.sep), key + ' must not name the personal account');
    assert.ok(fs.statSync(boot.env[key]).isDirectory());
  }
  const offline=prepareEmployee(root,{...envelope,modelSession:null},envelope.origin,wid);
  assert.equal(offline.gatewayEnv.WORKBENCH_INFERENCE_KEY,'unavailable');
});
