const {test} = require('node:test');
const assert = require('node:assert/strict');
const {EventEmitter, once} = require('node:events');
const {createServer} = require('node:http');
const {setImmediate: turn} = require('node:timers/promises');
const {Workbench} = require('../workbench.cjs');
const {monitorLease} = require('../session.cjs');
const {nativeSession} = require('../native-session.cjs');

test('idle heartbeats renew both grants, retry before expiry, and never revive an expired lease',async t => {
  const start = 10_000;
  const period = 600_000;
  t.mock.timers.enable({apis:['Date','setTimeout'],now:start});
  let calls = 0, expired = 0, finish;
  const lease = monitorLease({expires:start+3*period, onExpired:() => expired++, heartbeat:async () => {
    calls++;
    if (calls === 1) throw Error('network');
    if (calls === 2) return Date.now()+3*period;
    return new Promise(resolve => { finish = resolve; });
  }});
  async function tick(ms) { t.mock.timers.tick(ms); await turn(); }
  await tick(period-1); assert.equal(calls,0);
  await tick(1); assert.equal(calls,1);
  await tick(30_000); assert.equal(calls,2);
  await tick(period); assert.equal(calls,3);
  lease.check(); lease.check(); await turn(); assert.equal(calls,3);
  await tick(period*2); assert.equal(expired,1);
  finish(Date.now()+period*3);
  await turn(); lease.check(); await tick(period); assert.equal(calls,3); assert.equal(expired,1);
});

test('a rejected heartbeat prompts immediately rather than retrying a revoked grant', async t => {
  t.mock.timers.enable({apis:['Date','setTimeout'],now:0});
  let expired=0,calls=0;
  monitorLease({expires:1_800_000,heartbeat:async()=>{calls++;throw Object.assign(Error(),{status:401});},onExpired:()=>expired++});
  t.mock.timers.tick(600_000); await turn();
  assert.equal(expired,1);
  t.mock.timers.tick(1_800_000); await turn(); assert.equal(calls,1);
});

const workspace = '32e58118-a057-4823-8dc9-ac4ca25787fd';
const other = '47e1ce3d-76c6-414d-b413-5245ce14ed60';
function deferred() {
  let resolve;
  const promise = new Promise(done => {resolve=done;});
  return {promise,resolve};
}

test('wake after expiry locks the live draft; only the original employee can resume, and quit tears down once', async t => {
  let current = workspace, logins = 0, stops = 0, scans = 0;
  let profileGrant = 'a'.repeat(43);
  const beats = [], logouts = [], prompts = [], gateways = [];
  const stopping = deferred(), allowStop = deferred();
  const api = createServer(async (req,res) => {
    let raw=''; for await (const piece of req) raw+=piece;
    const token = req.headers.authorization;
    switch(req.url) {
      case '/api/workbench/auth/exchange': return res.end(JSON.stringify({access_token:'test-'+ ++logins,expires_in:1800}));
      case '/api/workbench/me': return res.end(JSON.stringify({name:'Employee',workspace_id:current,skills:[]}));
      case '/model/v1/session':
        if (!profileGrant) return res.writeHead(503).end();
        return res.end(JSON.stringify({workspace_id:current,model:'alpha',models:['alpha'],access_token:profileGrant,expires_in:1800}));
      case '/api/workbench/auth/heartbeat':
        beats.push({method:req.method,token, type:req.headers['content-type'],body:JSON.parse(raw)});
        return res.end('{"expires_in":1800}');
      case '/api/workbench/auth/logout': logouts.push(token); return res.destroy();
      default: return res.writeHead(404).end();
    }
  });
  api.listen(0,'127.0.0.1'); await once(api,'listening');
  t.after(()=>{api.close(); api.closeAllConnections();});
  const origin = 'http://127.0.0.1:'+api.address().port;
  const completed = new EventEmitter();
  const createWorkbench = () => {
    const workbench = new Workbench({origin, deployment:true, openBrowser:async url => {
      scans++;
      const params = new URL(url).searchParams;
      const callback = new URL(params.get('redirect_uri'));
      callback.search = new URLSearchParams({state:params.get('state'),code:'code'});
      await fetch(callback);
    }});
    const heartbeat = workbench.heartbeat.bind(workbench);
    t.mock.method(workbench, 'heartbeat', async token => {
      const deadline = await heartbeat(token);
      completed.emit('heartbeat');
      return deadline;
    });
    return workbench;
  };
  const app = new EventEmitter(), powerMonitor = new EventEmitter();
  const exited = deferred(), restored = deferred();
  app.whenReady = () => Promise.resolve();
  app.quit = () => {
    let held = false;
    app.emit('before-quit',{preventDefault:()=>{held=true;}});
    if (!held) exited.resolve();
  };
  const draft = {text:'尚未发送的草稿', enabled:true, isDestroyed:()=>false,
    isEnabled(){return this.enabled;}, setEnabled(value){this.enabled=value; if(value) restored.resolve();}};
  const notices = new EventEmitter();
  const session = nativeSession({app,powerMonitor,BrowserWindow:{getAllWindows:()=>[draft]},dialog:{
    showMessageBox:({message}) => {const answer=deferred(); prompts.push(message); notices.emit('prompt',answer); return answer.promise;},
  }},{createWorkbench, startGateway:async envelope => {
    gateways.push(envelope.profile.workspace_id);
    return async () => { if (++stops === 1) { stopping.resolve(); await allowStop.promise; } };
  }});
  t.after(()=>session.close());
  let now=Date.now(); t.mock.method(Date,'now',()=>now);
  await session.start(); session.attach(); await turn();
  assert.deepEqual(logouts,[]);
  async function expectBeat(expected) {
    const response = once(completed, 'heartbeat', {signal:AbortSignal.timeout(20_000)});
    now+=600_000; powerMonitor.emit('resume');
    await response;
    await turn();
    assert.equal(beats.length,expected);
  }
  await expectBeat(1);
  assert.deepEqual(beats[0],{method:'POST',token:'Bearer test-1',type:'application/json',body:{inference_token:profileGrant}});
  const firstPrompt=once(notices,'prompt');
  now+=1_800_001; powerMonitor.emit('resume'); powerMonitor.emit('resume');
  assert.equal(draft.enabled,false);
  await stopping.promise;
  powerMonitor.emit('resume'); await turn();
  assert.equal(scans,1); assert.deepEqual(prompts,[]);
  allowStop.resolve();
  const [first]=await firstPrompt;
  assert.equal(stops,1);
  assert.deepEqual(logouts,['Bearer test-1']);
  current=other;
  const wrongPrompt=once(notices,'prompt'); first.resolve({response:0});
  const [wrong]=await wrongPrompt;
  assert.match(prompts.at(-1),/原员工/); assert.equal(draft.enabled,false);
  current=workspace; profileGrant=null; wrong.resolve({response:0});
  await restored.promise;
  assert.equal(draft.text,'尚未发送的草稿');
  assert.deepEqual(gateways,[workspace,workspace]);
  assert.equal(scans,3);
  await expectBeat(2);
  assert.deepEqual(beats[1].body,{inference_token:null}); assert.equal(beats[1].token,'Bearer test-3');
  app.quit(); app.quit(); await exited.promise;
  assert.equal(stops,2);
  assert.deepEqual(logouts,['Bearer test-1','Bearer test-2','Bearer test-3']);
});
