const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const [variant,root,origin] = process.argv.slice(2);
const ticket = path.resolve(__dirname,'..');
const launch = path.join(variant === 'before' ? path.join(ticket,'../login-baseline') : ticket,'enterprise-workbench/desktop');
const {Workbench} = require(path.join(launch,'workbench.cjs'));
const {DesktopSession} = require(path.join(launch,'session.cjs'));
const {prepareEmployee} = require(path.join(launch,'windows.cjs'));
const counts = {exchange:0,me:0,grant:0};
const send = global.fetch;
global.fetch = (url,opts) => {
  const parsed = new URL(url);
  const route = parsed.origin === origin && ({'/api/workbench/auth/exchange':'exchange','/api/workbench/me':'me','/model/v1/session':'grant'})[parsed.pathname];
  if (route) counts[route]++;
  return send(url,opts);
};
async function main() {
  let confirmed,prepared;
  const ctl = new Workbench({origin,deployment:true,openBrowser:async url => {
    const consent = await fetch(url,{redirect:'manual'});
    const callback = new URL(consent.headers.get('location'));
    assert.ok(callback.origin === origin);
    const authorized = await fetch(callback,{redirect:'manual',headers:{Cookie:consent.headers.get('set-cookie').split(';')[0]}});
    assert.equal(authorized.status,303);
    confirmed=performance.now();
    const local = new URL(authorized.headers.get('location'));
    assert.ok(local.hostname==='127.0.0.1' && local.pathname==='/callback');
    await fetch(local,{redirect:'error'});
  }});
  const session = new DesktopSession({createWorkbench:()=>ctl,onExpired:()=>{},startGateway:async envelope=>{
    assert.ok(envelope.modelSession);
    const boot=prepareEmployee(root,envelope,origin,envelope.profile.workspace_id);
    assert.ok(fs.statSync(boot.env.HERMES_DESKTOP_CWD).isDirectory());
    prepared=performance.now(); return async()=>{};
  }});
  try {await session.start(); assert.deepEqual(counts,{exchange:1,me:variant==='before'?2:1,grant:1});}
  finally {await session.close();}
  console.log(JSON.stringify({scope:'Darwin Node DesktopSession, synthetic HTTP identity/API/model, confirmed callback through local prepareEmployee',variant,counts,ms:Math.round((prepared-confirmed)*10)/10}));
}
main().catch(()=>{console.error('HTTP launch probe failed');process.exitCode=1;});
