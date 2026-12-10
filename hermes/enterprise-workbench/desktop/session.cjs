const {UserError} = require('./auth.cjs');

const PERIOD = 600_000;
const RETRY = 30_000;

// Electron timers can be suspended for hours. The wall-clock deadline applies even
// while a request is in flight, and only the current lease can schedule another beat.
function monitorLease({expires, heartbeat, onExpired, now = () => Date.now(), schedule = setTimeout, cancel = clearTimeout}) {
  let due = Math.min(now() + PERIOD, now() + Math.max(1, (expires - now()) / 2));
  let retry = RETRY;
  let timer, pending = false, stopped = false;
  function stop() {
    stopped = true;
    cancel(timer);
  }
  function expire() {
    stop();
    onExpired();
  }
  function check() {
    if (stopped) return;
    cancel(timer);
    const time = now();
    if (time >= expires) return expire();
    if (!pending && time >= due) {
      pending = true;
      Promise.resolve().then(heartbeat).then(deadline => {
        if (stopped) return;
        if (now() >= expires) return expire();
        expires = deadline;
        due = time + PERIOD;
        retry = RETRY;
      }, error => {
        if (stopped) return;
        if ([401, 403].includes(error.status)) return expire();
        due = now() + Math.min(retry, Math.max(1000, (expires - now()) / 2));
        retry = Math.min(120_000, retry * 2);
      }).finally(() => { pending = false; check(); });
    }
    timer = schedule(check, Math.min(expires, pending ? expires : due) - time);
  }
  check();
  return {stop, check};
}

class DesktopSession {
  #active;
  #workspace;
  #closed = false;
  constructor({createWorkbench, startGateway, onExpired}) {
    Object.assign(this, {createWorkbench, startGateway, onExpired});
  }
  async start() {
    if (this.#closed || this.#active) throw Error('Session already active or closed');
    const ctl = this.createWorkbench();
    const abort = new AbortController();
    const state = {ctl, abort};
    this.#active = state;
    state.starting = (async () => {
      await ctl.login(abort.signal);
      abort.signal.throwIfAborted();
      const envelope = await ctl.verifiedLaunch();
      abort.signal.throwIfAborted();
      const workspace = envelope.profile.workspace_id;
      if (this.#workspace && this.#workspace !== workspace) throw new UserError('请使用原员工账号扫码以继续编辑当前草稿。');
      const inference = envelope.modelSession?.access_token ?? null;
      const expires = Math.min(ctl.expiresAt, inference ? Date.now() + envelope.modelSession.expires_in * 1000 : Infinity);
      if (Date.now() >= expires) throw new UserError('登录已到期，请重新扫码。');
      state.lease = monitorLease({expires, heartbeat:() => ctl.heartbeat(inference), onExpired:() => {
        const released = this.#release(state);
        this.onExpired(released);
      }});
      state.stopGateway = await this.startGateway(envelope, abort.signal);
      abort.signal.throwIfAborted();
      this.#workspace = workspace;
    })();
    try { await state.starting; } catch (error) { await this.#release(state); throw error; }
  }
  resume() { this.#active?.lease?.check(); }
  #release(state) {
    if (!state.released) {
      state.lease?.stop();
      state.abort.abort();
      state.released = (async () => {
        await state.starting.catch(() => {});
        try { await Promise.all([state.stopGateway?.(), state.ctl.logout()]); }
        finally { if (this.#active === state) this.#active = undefined; }
      })();
    }
    return state.released;
  }
  async close() {
    this.#closed = true;
    if (this.#active) await this.#release(this.#active);
  }
}
module.exports = {DesktopSession, monitorLease};
