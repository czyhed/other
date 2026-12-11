const {test}=require('node:test');
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const path=require('node:path');
const {readModelSession}=require('../model-session.cjs');

test('a malformed grant degrades only for the verified workspace',()=>{
  assert.equal(readModelSession({workspace_id:'employee-a'},'employee-a'),null);
  assert.throws(()=>readModelSession({workspace_id:'employee-b'},'employee-a'),/工作区/);
  assert.throws(()=>readModelSession({},'employee-a'),/工作区/);
});

test('the employee entry resolves all local imports from the package input list alone', async t => {
  const fs = require('node:fs');
  const desktop = path.resolve(__dirname,'../../../apps/desktop');
  const cwd = fs.mkdtempSync(path.join(require('node:os').tmpdir(),'employee-inputs-'));
  t.after(()=>fs.rmSync(cwd,{recursive:true,force:true}));
  const script = `const c=require('./electron-builder.config.cjs'); console.log(JSON.stringify({entry:c.extraMetadata.main,files:c.files.find(x=>x.to==='enterprise')}))`;
  const output = execFileSync(process.execPath,['-e',script],{cwd:desktop,encoding:'utf8',env:{...process.env,HERMES_DESKTOP_VARIANT:'bundled',WORKBENCH_WINDOWS_BUILD:'1'}});
  const {entry,files} = JSON.parse(output.trim().split('\n').at(-1));
  fs.mkdirSync(path.join(cwd,files.to));
  for (const file of fs.globSync(files.filter, {cwd: files.from})) {
    const source = path.join(files.from, file);
    if (!fs.statSync(source).isFile()) continue;
    const destination = path.join(cwd, files.to, file);
    fs.mkdirSync(path.dirname(destination), {recursive: true});
    fs.copyFileSync(source, destination);
  }
  await require(path.join(desktop,'node_modules/esbuild')).build({entryPoints:[path.join(cwd,entry)],bundle:true,write:false,platform:'node',format:'esm',external:['electron']});
});

test('consecutive employee builds get increasing MSIX versions and leave hermes links to the regular app',()=>{
  const desktop=path.resolve(__dirname,'../../../apps/desktop');
  const inspect=`const cfg=require('./electron-builder.config.cjs');
    const {createRequire}=require('node:module');
    const fromBuilder=createRequire(require.resolve('electron-builder'));
    const dist=require('node:path').dirname(fromBuilder.resolve('app-builder-lib'));
    const {AppInfo}=require(dist+'/appInfo.js');
    const version=AppInfo.prototype.getVersionInWeirdWindowsForm.call({version:cfg.extraMetadata.version || '0.0.0'},cfg.msix.setBuildNumber);
    console.log(JSON.stringify({version,displayName:cfg.msix.displayName,product:cfg.extraMetadata.productName,icon:cfg.win.icon,schemes:(cfg.protocols||[]).flatMap(p=>p.schemes)}));`;
  function build(employee,epoch){
    const output=execFileSync(process.execPath,['-e',inspect],{cwd:desktop,encoding:'utf8',env:{...process.env,HERMES_DESKTOP_VARIANT:'bundled',WORKBENCH_WINDOWS_BUILD:employee,WORKBENCH_BUILD_EPOCH:String(epoch)}});
    return JSON.parse(output.trim().split('\n').at(-1));
  }
  const first=build('1',1796212800),second=build('1',1796212801);
  assert.equal(first.displayName,'AJAZZ AI 工作台');
  assert.equal(first.product,first.displayName);
  assert.ok(require('node:fs').existsSync(path.resolve(desktop, first.icon)));
  assert.deepEqual(first.schemes,[]);
  assert.deepEqual(second.schemes,[]);
  const {storePackageVersionAt}=require('../../../scripts/msix-shared.mjs');
  assert.equal(first.version,storePackageVersionAt(1796212800));
  assert.equal(second.version,storePackageVersionAt(1796212801));
  assert.ok(build('0',1796212801).schemes.includes('hermes'));
});
