// macOS: node session-gui.cjs /path/to/prepared/hermes/python /path/to/prepared/runtime
// Uses the production ESM entry and an isolated native bundle. Only browser, PM,
// remote service and native dialog responses are substituted in this harness.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {createServer} = require('node:http');
const {once} = require('node:events');
const {execFileSync} = require('node:child_process');
const repo = path.resolve(__dirname,'../..');
const desktop = path.join(repo,'apps/desktop');
const workspace = '32e58118-a057-4823-8dc9-ac4ca25787fd';
const key = index => String(index).repeat(43);

exports.configure = (electron, root, python, runtime) => {
  const appPath = path.join(root,'app');
  electron.app.setAppPath(appPath);
  electron.dialog.showErrorBox = () => {};
  const windows = require('../desktop/windows.cjs');
  const describe = windows.launchFailureMessage;
  windows.launchFailureMessage = (stage,error) => {
    const safe = describe(stage,error);
    const frames = String(error?.stack).split('\n').filter(line=>line.startsWith('    at ')).slice(0,4);
    fs.writeFileSync(path.join(root,'startup-error'),[safe,error?.name,error?.code,error?.code==='MODULE_NOT_FOUND' ? /^Cannot find module '[^']+'/.exec(error.message)?.[0] : '',...frames].join('\n'));
    return safe;
  };
  require('../desktop/main.cjs').macRuntime = () => ({root, desktop:appPath, config:path.join(root,'config.json'),
    supervisor:path.join(repo,'enterprise-workbench/runtime/owned_gateway.py'), prepare:async boot => {
      const env = {PATH:process.env.PATH, TMPDIR:os.tmpdir(), LANG:'en_US.UTF-8', USER:os.userInfo().username,
        HERMES_RUNTIME_DIR:runtime, PYTHONPATH:repo, HERMES_DESKTOP_HERMES_ROOT:repo, HERMES_DESKTOP_PYTHON:python};
      execFileSync(python,[path.join(repo,'scripts/workbench/validation_profile.py'),boot.base,'employee',boot.skills,JSON.stringify(boot.policy)],
        {cwd:repo,env:{...env,...boot.env,HERMES_HOME:path.join(boot.env.HERMES_HOME,'profiles/employee')},stdio:'ignore'});
      return {python,env};
    }});
  require('../desktop/windows.cjs').openPrivateLogin = async url => {
    const query = new URL(url).searchParams;
    const callback = new URL(query.get('redirect_uri'));
    callback.search = new URLSearchParams({state:query.get('state'),code:'fixture'});
    await fetch(callback);
  };
  const show = electron.dialog.showMessageBox.bind(electron.dialog);
  let prompts = 0;
  electron.dialog.showMessageBox = (...args) => {
    const options = args.at(-1);
    if (!options?.buttons?.includes('重新扫码')) return show(...args);
    if (++prompts > 1) fs.writeFileSync(path.join(root,'startup-error'),options.message);
    return Promise.resolve({response:prompts>1 ? 1 : 0});
  };
};

async function main(python,runtime,renderer=path.join(desktop,'dist')) {
  assert.ok(python && runtime,'Pass prepared Python and runtime paths');
  const root = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()),'wb-gui-'));
  const appPath = path.join(root,'app');
  const dist = path.join(appPath,'dist');
  const observed = {logins:0, granted:0, revoked:[], turns:[]};
  const api = createServer(async (req,res) => {
    let raw=''; for await (const chunk of req) raw+=chunk;
    const json = body => res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(body));
    switch(req.url) {
      case '/api/workbench/auth/exchange': return json({access_token:'desktop-'+ ++observed.logins,expires_in:1800});
      case '/api/workbench/me': return json({name:'Employee',workspace_id:workspace,skills:[]});
      case '/model/v1/session': return json({workspace_id:workspace,access_token:key(++observed.granted),expires_in:1800,model:'fixture',models:['fixture']});
      case '/api/workbench/auth/logout': observed.revoked.push(req.headers.authorization); return res.writeHead(503).end();
      case '/api/workbench/auth/heartbeat': return json({expires_in:1800});
      case '/model/v1/chat/completions': {
        if (req.headers.authorization !== 'Bearer '+key(observed.granted)) return res.writeHead(401).end();
        if (!JSON.parse(raw).stream) return json({choices:[{message:{role:'assistant',content:'test'}}]});
        observed.turns.push(observed.granted);
        res.writeHead(200,{'Content-Type':'text/event-stream'});
        const chunk = {id:'fixture',object:'chat.completion.chunk',model:'fixture',choices:[{index:0,delta:{role:'assistant',content:'RecoveredAnswer'},finish_reason:'stop'}]};
        return res.end('data: '+JSON.stringify(chunk)+'\n\ndata: [DONE]\n\n');
      }
      default: return res.writeHead(404).end();
    }
  });
  let gui;
  try {
    api.listen(0,'127.0.0.1'); await once(api,'listening');
    fs.writeFileSync(path.join(root,'config.json'), JSON.stringify({api_origin:'http://127.0.0.1:'+api.address().port}));
    fs.writeFileSync(path.join(root,'native.active'),'');
    fs.mkdirSync(dist,{recursive:true});
    const {bundleElectronMain,electronOutputs} = await import(pathToFileURL(path.join(desktop,'scripts/bundle-electron-main.mjs')));
    await bundleElectronMain({source:repo,out:dist,dev:true});
    for (const name of fs.readdirSync(renderer)) if (!Object.values(electronOutputs).includes(name)) {
      fs.cpSync(path.join(renderer,name),path.join(dist,name),{recursive:true});
    }
    for (const name of ['node_modules','native']) if (!fs.existsSync(path.join(dist,name))) {
      fs.symlinkSync(path.join(desktop,'dist',name),path.join(dist,name));
    }
    for (const name of ['package.json','product-identity.cjs','node_modules','assets']) fs.symlinkSync(path.join(desktop,name),path.join(appPath,name));
    const boot = path.join(root,'fixture.mjs');
    fs.writeFileSync(boot,`import electron from 'electron'; import fixture from ${JSON.stringify(pathToFileURL(__filename).href)};
      fixture.configure(electron,...${JSON.stringify([root,python,runtime])}); await import(${JSON.stringify(pathToFileURL(path.join(repo,'enterprise-workbench/desktop/windows-entry.mjs')).href)});`);
    const {_electron} = require(path.join(desktop,'node_modules/@playwright/test'));
    gui = await _electron.launch({args:[boot],executablePath:path.join(desktop,'node_modules/electron/dist/Electron.app/Contents/MacOS/Electron'),timeout:90_000});
    const page = await gui.firstWindow({timeout:60_000});
    const diagnostics=[];
    page.on('console',msg=>{if(['error','warning','warn'].includes(msg.type())) diagnostics.push(msg.text());});
    page.on('pageerror',err=>diagnostics.push(err.message));
    gui.diagnostics=diagnostics;
    await page.getByRole('button',{name:/不用了|No thanks/i}).first().click({timeout:5000}).catch(()=>{});
    const input = page.locator('[contenteditable="true"]').first();
    await input.fill('Preserve and send this draft',{timeout:60_000});
    await page.waitForFunction(()=>Array.from(document.querySelectorAll('form button[type="submit"]')).at(-1)?.disabled===false,null,{timeout:30_000});
    const pidFile = path.join(root,'workspaces',workspace,'hermes/gateway.pid');
    const owner = () => JSON.parse(fs.readFileSync(pidFile)).pid;
    const before = owner();
    assert.deepEqual(observed.revoked,[]);
    await gui.evaluate(({powerMonitor}) => new Promise((resolve,reject) => {
      const timeout = setTimeout(()=>reject(Error('Timed out waiting for the replacement gateway')),90_000);
      process.once('workbench-gateway-restored',()=>{clearTimeout(timeout);resolve();});
      const realNow = Date.now;
      Date.now = () => realNow()+1_801_000;
      try {powerMonitor.emit('resume');} finally {Date.now = realNow;}
    }));
    const after = owner(); assert.notEqual(after,before);
    assert.equal(await input.innerText(),'Preserve and send this draft');
    await page.locator('form button[type="submit"]').last().click({timeout:60_000});
    await page.getByText('RecoveredAnswer',{exact:false}).first().waitFor({timeout:60_000});
    assert.deepEqual(observed.turns,[2]);
    const closed = gui.waitForEvent('close',{timeout:30_000});
    await gui.evaluate(({BrowserWindow}) => {
      const main = BrowserWindow.getAllWindows().find(win => win.webContents.getURL().includes('index.html'));
      if (!main) throw Error('Missing chat window');
      setImmediate(() => main.close());
    });
    await closed; gui=undefined;
    assert.deepEqual(observed.revoked,['Bearer desktop-1','Bearer desktop-2']);
    for (const pid of [before,after]) assert.throws(()=>process.kill(pid,0),{code:'ESRCH'});
    console.log('PASS: stale marker, wake, same-page draft send with renewed grant, primary close and gateway exit');
  } catch (error) {
    const failure=path.join(root,'startup-error');
    console.error(`Fixture counts: scans=${observed.logins}, grants=${observed.granted}, logout=${observed.revoked.length}, turns=${observed.turns.length}`);
    if (fs.existsSync(failure)) throw Error(fs.readFileSync(failure,'utf8'));
    if (gui?.windows()[0]) {
      const text = await gui.windows()[0].locator('body').innerText({timeout:1000}).catch(()=> '');
      const page=gui.windows()[0];
      const probe=await page.evaluate(async()=>{
        try {const c=await window.hermesDesktop.getConnection('employee'); return {id:c.gatewayEndpoint?.instance_id,logs:c.logs?.slice(-12)};}
        catch(e) {return String(e.message);}
      }).catch(()=> '');
      console.error([text,...new Set(gui.diagnostics || []),JSON.stringify(probe)].join('\n').replace(/https?:\/\/\S+|[A-Za-z0-9_-]{32,}|desktop-\d+/g,'[redacted]').slice(-3000));
    }
    throw error;
  } finally {
    if(gui) await gui.close().catch(()=>{});
    api.close(); api.closeAllConnections(); fs.rmSync(root,{recursive:true,force:true});
  }
}
if(require.main===module) main(...process.argv.slice(2)).catch(err=>{console.error(err.message);process.exitCode=1;});
