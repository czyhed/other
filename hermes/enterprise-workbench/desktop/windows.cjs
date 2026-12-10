const fs=require('node:fs');
const path=require('node:path');
const {createHash}=require('node:crypto');
const {readProfile,trustedOrigin,UserError}=require('./auth.cjs');

const launchErrors={
  config:'无法读取工作台安装配置，请重新安装 AJAZZ AI 工作台。',
  login:'无法完成钉钉登录，请检查网络后重新打开工作台。',
  identity:'无法取得当前员工的工作区，请检查企业服务连接后重试。',
  profile:'无法准备本机员工工作区，请检查安装是否完整、磁盘是否可写。',
  gateway:'本机网关未能启动，请退出工作台后重新打开。',
  desktop:'无法加载工作台窗口，请重新打开工作台。若仍失败，请修复安装。'
};
function launchFailureMessage(stage,error) {
  if (error instanceof UserError) return error.message;
  if (stage==='gateway') {
    const messages={
      AJAZZ_GATEWAY_OCCUPIED:'当前员工工作区仍被本机网关占用。请退出已打开的工作台后重试；若已退出，请重启 Windows 再打开。',
      AJAZZ_GATEWAY_TIMEOUT:'等待本机网关启动超时，请退出工作台后重新打开。',
      AJAZZ_GATEWAY_EXIT:'本机网关在启动时退出，请重新打开工作台。',
      AJAZZ_GATEWAY_PROTOCOL:'本机网关返回了无效的启动响应，请修复工作台安装。'
    };
    if (Object.hasOwn(messages,error?.code)) return messages[error.code];
  }
  return launchErrors[stage];
}

function dir(p) {
  if (!fs.existsSync(p)) fs.mkdirSync(p,{mode:0o700});
  const stat=fs.lstatSync(p);
  if (!stat.isDirectory() || stat.isSymbolicLink()) throw Error('工作区目录无效');
  return p;
}
function prepareEmployee(root,envelope,origin,wid) {
  if (trustedOrigin(origin)!==envelope.origin) throw Error('企业地址不一致');
  const profile=readProfile(envelope.profile);
  if (profile.workspace_id!==wid) throw Error('工作区不一致');
  const base=dir(path.join(dir(path.join(dir(root),'workspaces')),wid));
  const [home,files,desktop,user,generations]=['hermes','files','desktop','user','company-skills'].map(n=>dir(path.join(base,n)));
  dir(path.join(dir(path.join(home,'profiles')),'employee'));
  const skills=path.join(generations,createHash('sha256').update(JSON.stringify(profile.skills)).digest('hex'));
  if (!fs.existsSync(skills)) {
    const tmp=fs.mkdtempSync(path.join(generations,'stage-'));
    try {
      for (const item of profile.skills) fs.writeFileSync(path.join(dir(path.join(tmp,item.name)),'SKILL.md'),item.content,{flag:'wx'});
      fs.renameSync(tmp,skills);
    } finally { if(fs.existsSync(tmp)) fs.rmSync(tmp,{recursive:true,force:true}); }
  }
  dir(skills);
  if(fs.readdirSync(skills).length!==profile.skills.length) throw Error('企业技能目录已变更');
  for(const item of profile.skills){
    const folder=dir(path.join(skills,item.name));const file=path.join(folder,'SKILL.md');
    if(fs.readdirSync(folder).length!==1 || !fs.lstatSync(file).isFile() || fs.readFileSync(file,'utf8')!==item.content) throw Error('企业技能内容已变更');
  }
  const s=envelope.modelSession;
  const policy={url:origin+'/model/v1',model:s?.model??'enterprise-unavailable',models:s?.models??['enterprise-unavailable']};
  const appData=dir(path.join(user,'AppData'));
  const env={HOME:user,USERPROFILE:user,APPDATA:dir(path.join(appData,'Roaming')),LOCALAPPDATA:dir(path.join(appData,'Local')),
    HERMES_HOME:home,HERMES_DESKTOP_USER_DATA_DIR:desktop,
    HERMES_DESKTOP_CWD:files,HERMES_DESKTOP_ISOLATED_BACKEND:'1',HERMES_DESKTOP_CDP_PORT:'off',
    HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION:'1',WORKBENCH_MODEL_POLICY:JSON.stringify(policy)};
  const gatewayEnv={...env,WORKBENCH_INFERENCE_KEY:s?.access_token??'unavailable'};
  return {base,skills,env,gatewayEnv,policy};
}
function privateBrowsers() {
  if (process.platform === 'darwin') return [
    ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '--incognito'],
    ['/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', '--inprivate'],
  ];
  return [process.env['ProgramFiles(x86)'], process.env.ProgramFiles].filter(Boolean).flatMap(dir => [
    [path.join(dir, 'Microsoft', 'Edge', 'Application', 'msedge.exe'), '--inprivate'],
    [path.join(dir, 'Google', 'Chrome', 'Application', 'chrome.exe'), '--incognito'],
  ]);
}

async function openPrivateLogin(url, root, signal, browsers = privateBrowsers(), spawn = require('node:child_process').spawn) {
  for (const [exe, privateFlag] of browsers) {
    if (!fs.existsSync(exe)) continue;
    signal.throwIfAborted();
    // Chromium shares even private cookies across windows in the same running profile.
    const profile = fs.mkdtempSync(path.join(root, 'login-'));
    const child = spawn(exe, [privateFlag, '--no-first-run', '--no-default-browser-check',
      '--disable-gpu', '--new-window', '--user-data-dir='+profile, url], {stdio:'ignore'});
    const close = () => child.kill();
    signal.addEventListener('abort', close, {once:true});
    child.once('close', () => {
      signal.removeEventListener('abort', close);
      fs.rm(profile, {recursive:true, force:true, maxRetries:5, retryDelay:200}, () => {});
    });
    try { await require('node:events').once(child, 'spawn'); return; } catch { /* Try the next private browser. */ }
  }
  throw new UserError('需要 Microsoft Edge 或 Google Chrome 才能打开独立扫码窗口，请安装后重新登录。');
}
module.exports={prepareEmployee,openPrivateLogin,launchFailureMessage};
