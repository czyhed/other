// Drive the real desktop controller against a real HTTP server. The browser/DingTalk hop alone is synthetic.
const assert = require('node:assert/strict');
const path = require('node:path');
const {Workbench} = require('../desktop/workbench.cjs');
const [origin,dir] = process.argv.slice(2);
async function browser(start) {
  assert.equal(new URL(start).origin,origin);
  const challenge=await fetch(start,{redirect:'manual'});
  assert.equal(challenge.status,302);
  const auth=new URL(challenge.headers.get('location'));
  assert.equal(auth.hostname,'login.dingtalk.com'); // Never navigate there in an offline check.
  const cookie=challenge.headers.get('set-cookie').split(';')[0];
  const cb=new URL('/auth/callback',origin);
  cb.search=new URLSearchParams({code:'only-this-local-check',state:auth.searchParams.get('state')});
  const approved=await fetch(cb,{redirect:'manual',headers:{Cookie:cookie}});
  assert.equal(approved.status,302);
  const local=new URL(approved.headers.get('location'));
  assert.equal(local.origin,'http://127.0.0.1:'+new URL(start).searchParams.get('port'));
  assert.equal((await fetch(local,{redirect:'error'})).status,200);
}
(async()=>{
  const ctl=new Workbench({origin,openBrowser:browser,marker:path.join(dir,'native.active'),script:path.join(dir,'capture')});
  await ctl.runEmployeeSession();
  assert.equal(ctl.status().locked,false);
  assert.equal(ctl.status().displayName,'');
  const fs=require('node:fs/promises');
  const data=JSON.parse(await fs.readFile(path.join(dir,'received.json'),'utf8'));
  assert.equal(data.origin,origin);
  assert.equal(data.modelSession,null); // unconfigured model service must not block access to local history
  assert.deepEqual(Object.keys(data.profile).sort(),['display_name','skills','workspace_id']);
  assert.equal(data.profile.skills[0].name,'brief');assert.equal(data.profile.workspace_id,process.argv[4]);
  console.log('PASS: official login redirect → verified callback → automatic native launch → logout');
})().catch(e=>{console.error(e.message);process.exitCode=1;});
