// Isolated fixture: no personal home, provider key, or paid model.
const fs=require('node:fs'),path=require('node:path'),{execFileSync}=require('node:child_process');
const {Workbench}=require('../desktop/workbench.cjs'),{prepareEmployee}=require('../desktop/windows.cjs');
const repo=path.resolve(__dirname,'../..'),appDir=path.join(repo,'apps/desktop');
const {_electron}=require(path.join(appDir,'node_modules/@playwright/test'));
const [root,origin,python,wid,proof]=process.argv.slice(2);
(async()=>{
  const deployment=['deployment','deployment-offline'].includes(process.argv[7]);
  const offline=['offline','deployment-offline'].includes(process.argv[7]);
  const ctl=new Workbench({origin,deployment,marker:path.join(root,'active'),openBrowser:async start=>{
    const first=await fetch(start,{redirect:'manual'}), state=new URL(first.headers.get('location')).searchParams.get('state');
    const cb=deployment ? new URL(first.headers.get('location')) : new URL('/auth/callback',origin);
    if (!deployment) cb.search=new URLSearchParams({state,code:'only-this-local-check'});
    if(cb.origin!==origin) throw Error('Fixture callback left loopback origin');
    const ok=await fetch(cb,{redirect:'manual',headers:{Cookie:first.headers.get('set-cookie').split(';')[0]}});
    await fetch(ok.headers.get('location'),{redirect:'error'});
  }});
  await ctl.login();let gui,stopGateway;
  try {
    const envelope=await ctl.verifiedLaunch();
    if(deployment && !offline && !envelope.modelSession) throw Error('No published model grant');
    const boot=prepareEmployee(root,envelope,origin,wid || envelope.profile.workspace_id);
    const env={PATH:process.env.PATH,USER:process.env.USER||'employee',LANG:'en_US.UTF-8',TMPDIR:root,...boot.env,PYTHONPATH:repo,PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1',HERMES_RUNTIME_DIR:process.env.HERMES_TEST_RUNTIME,HERMES_DESKTOP_HERMES_ROOT:repo,HERMES_DESKTOP_PYTHON:python};
    if(!env.HERMES_RUNTIME_DIR)throw Error('Set HERMES_TEST_RUNTIME to an existing prepared Hermes runtime');
    execFileSync(python,[path.join(repo,'scripts/workbench/validation_profile.py'),boot.base,'employee',boot.skills,JSON.stringify(boot.policy)],{cwd:repo,env:{...env,HERMES_HOME:path.join(env.HERMES_HOME,'profiles/employee')},stdio:'inherit'});
    fs.writeFileSync(path.join(env.HERMES_DESKTOP_CWD,'check.txt'),proof);
    stopGateway=await require('../desktop/owned-gateway.cjs').startGateway(python,path.join(repo,'enterprise-workbench/runtime/owned_gateway.py'),{...env,...boot.gatewayEnv},env.HERMES_DESKTOP_CWD,'inherit');
    gui=await _electron.launch({executablePath:path.join(appDir,'node_modules/electron/dist/Electron.app/Contents/MacOS/Electron'),args:[appDir,'--profile','employee'],env,cwd:env.HERMES_DESKTOP_CWD,chromiumSandbox:true,timeout:30000});
    if(await gui.evaluate(()=>Object.hasOwn(process.env,'WORKBENCH_INFERENCE_KEY'))) throw Error('Inference credential inherited by Electron');
    console.log('Employee Electron launched with isolated environment');
    const page=await gui.firstWindow({timeout:30000});const input=page.locator('[contenteditable="true"]').first();
    try {
      await page.getByRole('button',{name:/不用了|No thanks/i}).first().click({timeout:8000}).catch(()=>{});
      await input.fill('Read check.txt with read_file, then reply.',{timeout:45000});await page.locator('form button[type="submit"]').last().click({timeout:20000});
      if(offline) {
        await page.getByText(/企业模型未就绪|企业模型不可用/).first().waitFor({timeout:20000});
        if(await page.getByText('我有 API 密钥',{exact:true}).isVisible())throw Error('个人设置向导打开');
        return;
      }
      await page.getByText('VisibleFirstPiece',{exact:false}).first().waitFor({timeout:50000});
      console.log('First incremental reply rendered');
      fs.writeFileSync(path.join(root,'release'),'');
      await page.getByText('VisibleFirstPiece '+proof,{exact:false}).first().waitFor({timeout:25000});
      console.log('Final reply rendered');
    }catch(err){console.error((await page.locator('body').innerText()).slice(-1800));throw err;}
  }finally{
    // The window may still show its interactive quit-confirmation sheet just after a turn.
    // This test owns its Electron instance, and the gateway and server grant have separate owners.
    if(gui){
      const closed=gui.waitForEvent('close',{timeout:12000});
      await gui.evaluate(({app})=>{setImmediate(()=>app.exit(0));});
      await closed;
    }
    if(stopGateway)await stopGateway();
    await ctl.logout();
  }
})().catch(e=>{console.error(e.message);process.exitCode=1;});
