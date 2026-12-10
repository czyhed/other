// Electron waits for this ESM entry before ready. Only verified identity selects
// the native app's userData, workspace, and gateway on both enterprise platforms.
import electron from 'electron';
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import controller from './workbench.cjs';
import windows from './windows.cjs';
import auth from './auth.cjs';
import gateway from './owned-gateway.cjs';
import native from './native-session.cjs';
import mac from './main.cjs';

const {app, dialog} = electron;
const run = promisify(execFile);
function windowsRuntime() {
  const resources = process.resourcesPath;
  const root = path.join(process.env.LOCALAPPDATA, 'Enterprise Workbench');
  const payload = path.join(resources, 'agent-payload');
  const {runtime} = JSON.parse(fs.readFileSync(path.join(resources, 'install-stamp.json'), 'utf8'));
  const python = path.join(payload, runtime.storePython);
  const repo = path.join(payload, runtime.repoDir);
  const env = {};
  for (const key of ['SystemRoot','WINDIR','ComSpec','TEMP','TMP','APPDATA','LOCALAPPDATA','ProgramFiles','ProgramFiles(x86)','ProgramData','USERNAME','USERDOMAIN','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','PATHEXT']) {
    if (process.env[key]) env[key] = process.env[key];
  }
  env.PATH = path.join(env.SystemRoot, 'System32')+';'+env.SystemRoot;
  const pythonEnv = {PYTHONPATH:[repo, path.join(payload, runtime.sitePackages)].join(path.delimiter), PYTHONNOUSERSITE:'1'};
  return {root, config:path.join(resources,'enterprise/config.json'), desktop:app.getAppPath(),
    supervisor:path.join(resources,'enterprise/owned_gateway.py'),
    async prepare(boot, workspace, signal) {
      await run(python, ['-P', path.join(resources,'enterprise/validation_profile.py'), boot.base, 'employee', boot.skills, JSON.stringify(boot.policy)],
        {cwd:repo, windowsHide:true, timeout:120_000, signal, env:{...env,...pythonEnv,...boot.env,
          HERMES_HOME:path.join(boot.env.HERMES_HOME,'profiles/employee'), PYTHONDONTWRITEBYTECODE:'1'}});
      return {python, env, gatewayEnv:pythonEnv};
    },
  };
}

async function startFromLoginPage(session, login, describeError) {
  let notice = '';
  while (await login.waitForLoginClick(app, notice)) {
    try {
      await session.start();
      return true;
    } catch (error) {
      notice = describeError(error);
    }
  }
  return false;
}

async function startDesktop(login) {
  let session, stage = 'config';
  try {
    const runtime = process.platform === 'darwin' ? mac.macRuntime(app) : windowsRuntime();
    const origin = auth.trustedOrigin(JSON.parse(fs.readFileSync(runtime.config,'utf8')).api_origin);
    fs.mkdirSync(runtime.root, {recursive:true, mode:0o700});
    app.setPath('userData', runtime.root);
    if (!app.requestSingleInstanceLock()) app.exit(0);
    else {
      session = native.nativeSession(electron, {
        createWorkbench:() => {
          stage = 'login';
          return new controller.Workbench({origin, deployment:true,
            openBrowser:(url, signal) => windows.openPrivateLogin(url, runtime.root, signal)});
        },
        async startGateway(envelope, signal) {
          stage = 'profile';
          const workspace = envelope.profile.workspace_id;
          const boot = windows.prepareEmployee(runtime.root, envelope, origin, workspace);
          const prepared = await runtime.prepare(boot, workspace, signal);
          stage = 'gateway';
          const env = {...prepared.env, ...boot.env, PYTHONNOUSERSITE:'1', PYTHONDONTWRITEBYTECODE:'1', HERMES_DESKTOP_SKIP_QUIT_CONFIRM:'1'};
          const stop = await gateway.startGateway(prepared.python, runtime.supervisor,
            {...env,...prepared.gatewayEnv,...boot.gatewayEnv}, boot.env.HERMES_DESKTOP_CWD, 'ignore', signal);
          try {
            if (firstLaunch) {
              for (const key of Object.keys(process.env)) if (!Object.hasOwn(env, key)) delete process.env[key];
              Object.assign(process.env, env);
              process.chdir(boot.env.HERMES_DESKTOP_CWD);
              firstLaunch = false;
            } else process.env.WORKBENCH_MODEL_POLICY = boot.env.WORKBENCH_MODEL_POLICY;
            return stop;
          } catch (err) { await stop(); throw err; }
        },
      });
      let firstLaunch = true;
      stage = 'login';
      if (login) {
        if (!await startFromLoginPage(session, login, error => windows.launchFailureMessage(stage, error))) {
          await session.close();
          app.exit(0);
          return;
        }
      } else await session.start();
      stage = 'desktop';
      session.attach();
      await import(pathToFileURL(path.join(runtime.desktop, 'dist/electron-main.mjs')).href);
    }
  } catch (error) {
    await session?.close();
    dialog.showErrorBox('AJAZZ AI 工作台', windows.launchFailureMessage(stage,error));
    app.exit(1);
  }
}

const login = process.platform === 'win32' ? (await import('./login/window.cjs')).default : null;
if (login && process.argv.includes(login.WINDOW_SWITCH)) login.showLoginWindow(electron);
else await startDesktop(login);
