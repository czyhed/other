const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');

function failure(code, message) {
  return Object.assign(new Error(message), { code });
}

function startGateway(python, supervisor, env, cwd, diagnostics = 'ignore', signal) {
  signal?.throwIfAborted();
  const {WORKBENCH_INFERENCE_KEY: grant = 'unavailable', ...childEnv} = env;
  const child = spawn(python, ['-P', supervisor], {
    cwd, env: childEnv, windowsHide: true, stdio: ['pipe', 'pipe', diagnostics],
  });
  const closed = new Promise(resolve => child.once('close', resolve));
  child.stdin.on('error', () => {}); // The supervisor can exit before an EOF is delivered.
  child.stdin.write(grant + '\n'); // Keep the write end open: subsequent EOF revokes the session.
  let stopping;
  function stop() {
    return stopping ??= shutdown();
  }
  async function shutdown() {
    child.stdin.end();
    // On Windows the kernel reaps the job even if the supervisor stalls during exit.
    const deadline = process.platform === 'win32' ? setTimeout(() => child.kill(), 15_000) : null;
    try { await closed; } finally { clearTimeout(deadline); }
  }
  signal?.addEventListener('abort', stop, {once:true});
  closed.then(() => signal?.removeEventListener('abort', stop));
  return new Promise((resolve, reject) => {
    // The supervisor allows up to five minutes for a progressing cold start.
    // Leave time for interpreter startup and for its own verdict to arrive.
    const timer = setTimeout(() => {
      reject(failure('AJAZZ_GATEWAY_TIMEOUT', '员工网关启动超时'));
    }, 330_000);
    const lines = createInterface({ input: child.stdout });
    child.once('error', () => {
      clearTimeout(timer);
      reject(failure('AJAZZ_GATEWAY_EXIT', '无法启动员工网关'));
    });
    closed.then(code => {
      clearTimeout(timer);
      if (code === 73) reject(failure('AJAZZ_GATEWAY_OCCUPIED', '上一次员工会话的网关仍在运行'));
      else if (code === 124) reject(failure('AJAZZ_GATEWAY_TIMEOUT', '员工网关启动超时'));
      else reject(failure('AJAZZ_GATEWAY_EXIT', '员工网关已退出'));
    });
    lines.once('line', line => {
      clearTimeout(timer);
      if (line === 'ready') resolve(stop);
      else reject(failure('AJAZZ_GATEWAY_PROTOCOL', '员工网关未就绪'));
    });
  }).catch(async err => {
    await stop();
    throw err;
  });
}

module.exports = { startGateway };
