const {DesktopSession} = require('./session.cjs');
const {UserError} = require('./auth.cjs');

function nativeSession({app, BrowserWindow, powerMonitor, dialog}, options) {
  let quitting, recovery, released = false, locked = false, ready = false;
  const disabled = new Set();
  function lock(window) {
    if (window.isEnabled()) {
      window.setEnabled(false);
      disabled.add(window);
    }
  }
  app.on('browser-window-created', (_, window) => { if (locked) lock(window); });
  const session = new DesktopSession({...options, onExpired: cleanup => {
    if (!ready || quitting) return;
    locked = true;
    process.emit('workbench-gateway-paused');
    BrowserWindow.getAllWindows().forEach(lock);
    recovery ??= recover(cleanup).catch(() => app.quit()).finally(() => { recovery = undefined; });
  }});
  async function recover(cleanup) {
    let message = '登录已到期，请重新扫码。当前草稿已保留。';
    await cleanup;
    while (!quitting) {
      const {response} = await dialog.showMessageBox({type:'warning', title:'AJAZZ AI 工作台',
        message, buttons:['重新扫码', '退出工作台'], defaultId:0, cancelId:1});
      if (quitting) return;
      if (response !== 0) { app.quit(); return; }
      try { await session.start(); }
      catch (err) {
        message = err instanceof UserError ? err.message : '无法恢复会话，请检查网络后重新扫码。';
        continue;
      }
      if (quitting) return;
      process.emit('workbench-gateway-restored');
      locked = false;
      for (const window of disabled) if (!window.isDestroyed()) window.setEnabled(true);
      disabled.clear();
      return;
    }
  }
  app.on('before-quit', event => {
    if (released) return;
    event.preventDefault();
    quitting ??= session.close().finally(() => { released = true; app.quit(); });
  });
  return {
    start:() => session.start(),
    close:() => session.close(),
    attach() {
      ready = true;
      const check = () => session.resume();
      app.whenReady().then(() => { powerMonitor.on('resume', check); check(); });
      app.on('browser-window-focus', check);
    },
  };
}
module.exports = {nativeSession};
