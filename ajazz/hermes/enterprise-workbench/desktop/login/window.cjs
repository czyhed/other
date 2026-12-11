const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {pathToFileURL} = require('node:url');

const WINDOW_SWITCH = '--workbench-login-window';
const LOGIN_CLICKED = 42;

// Keep the employee desktop pre-ready until its verified workspace is known.
// The short-lived login renderer has its own Chromium storage and receives no credentials.
function waitForLoginClick(app, notice) {
  const args = [WINDOW_SWITCH];
  if (notice) args.push(`--workbench-login-notice=${notice}`);
  const port = app.commandLine.getSwitchValue('remote-debugging-port');
  if (/^\d+$/.test(port)) args.push(`--remote-debugging-port=${port}`, '--remote-debugging-address=127.0.0.1');
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, args, {stdio: 'ignore'});
    child.once('error', reject);
    child.once('exit', (code, signal) => {
      if (code === LOGIN_CLICKED || code === 0) resolve(code === LOGIN_CLICKED);
      else reject(new Error(`Login window exited (${signal || code})`));
    });
  });
}

function showLoginWindow({app, BrowserWindow, ipcMain}) {
  const folder = path.join(process.env.LOCALAPPDATA, 'Enterprise Workbench', 'login-ui');
  fs.mkdirSync(folder, {recursive: true});
  app.setPath('userData', folder);
  // A Windows GUI executable can see EOF on stdin while its launcher is still alive.
  const owner = process.ppid;
  const ownerCheck = setInterval(() => {
    try { process.kill(owner, 0); }
    catch (error) { if (error.code === 'ESRCH') app.exit(0); }
  }, 2000);
  ownerCheck.unref();
  // The ESM entry must finish evaluating before Electron emits ready.
  app.whenReady().then(async () => {
    const html = path.join(__dirname, 'index.html');
    const window = new BrowserWindow({
      title: 'AJAZZ AI 工作台', width: 1200, height: 780, minWidth: 600, minHeight: 450,
      backgroundColor: '#fafaf7', icon: path.join(process.resourcesPath, 'icon.ico'),
      autoHideMenuBar: true, show: false,
      webPreferences: {sandbox: true, contextIsolation: true, nodeIntegration: false,
        partition: 'workbench-login', preload: path.join(__dirname, 'preload.cjs')},
    });
    window.setMenu(null);
    const contents = window.webContents;
    const trusted = event => event.sender === contents && event.senderFrame === contents.mainFrame &&
      event.senderFrame.url === pathToFileURL(html).href;
    contents.setWindowOpenHandler(() => ({action: 'deny'}));
    contents.on('will-navigate', event => event.preventDefault());
    ipcMain.handle('workbench:login-notice', event => trusted(event) ? app.commandLine.getSwitchValue('workbench-login-notice') : '');
    ipcMain.on('workbench:login-click', event => { if (trusted(event)) app.exit(LOGIN_CLICKED); });
    window.on('closed', () => app.quit());
    await window.loadFile(html);
    window.show();
  }).catch(() => app.exit(1));
}

module.exports = {WINDOW_SWITCH, waitForLoginClick, showLoginWindow};
