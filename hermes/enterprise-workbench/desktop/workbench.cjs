const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {UserError, trustedOrigin, readProfile, request, browserCode} = require('./auth.cjs');

class Workbench {
  #session = null;
  #child = null;
  #busy = false;
  #notice = '';
  constructor({origin, openBrowser, script, marker, deployment=false}) {
    this.deployment = deployment;
    this.prefix = deployment ? "/api/workbench" : "";
    this.origin = trustedOrigin(origin);
    this.openBrowser = openBrowser;
    this.script = script;
    this.marker = marker;
  }
  #locked() {return Boolean(this.#child || (this.marker && fs.lstatSync(this.marker, {throwIfNoEntry:false})));}
  get expiresAt() {return this.#session?.expires ?? 0;}
  async heartbeat(inferenceToken) {
    const session = this.#session;
    const sent = Date.now();
    if (!session || sent >= session.expires) throw new UserError('登录已到期，请重新扫码。');
    const result = await request(this.origin, this.prefix+'/auth/heartbeat', {
      method:'POST', token:session.token, body:{inference_token:inferenceToken},
    });
    if (result?.expires_in !== 1800) throw new UserError('工作台服务返回的会话时间无效。');
    if (this.#session === session && Date.now() < session.expires) session.expires = sent + result.expires_in * 1000;
    return session.expires;
  }
  status() {
    const profile=Date.now() < this.expiresAt ? this.#session.profile : null;
    return {displayName:profile?.display_name ?? '', workspaceId:profile?.workspace_id ?? '',
      assigned:profile?.skills.map(skill=>skill.name) ?? [], running:Boolean(this.#child),
      locked:this.#locked(), busy:this.#busy, notice:this.#notice};
  }
  async #exclusive(fn) {
    if (this.#locked()) throw new UserError('请先完全退出已打开的 Hermes 工作台，再切换账户。');
    if (this.#busy) throw new UserError('操作进行中，请稍候。');
    this.#busy=true;
    this.#notice='';
    try {return await fn();} finally {this.#busy=false;}
  }
  async #profile(token) {
    const data=await request(this.origin,this.prefix+'/me',{token});
    return readProfile(this.deployment ? {workspace_id:data.workspace_id,display_name:data.name,skills:data.skills ?? []} : data);
  }
  async login(signal) {
    return this.#exclusive(async () => {
      if (Date.now() < this.expiresAt) throw new UserError('请先退出当前账户。');
      const body=await browserCode(this.origin,this.openBrowser,120000,this.deployment,signal);
      const result=await request(this.origin,this.prefix+'/auth/exchange',{method:'POST',body});
      const token=result?.access_token, expires=Date.now()+result?.expires_in*1000;
      if (typeof token !== 'string' || !/^[\x21-\x7e]+$/.test(token) || !Number.isSafeInteger(result.expires_in) ||
          result.expires_in <= 0 || !Number.isSafeInteger(expires)) throw new UserError('登录响应无效，请重新登录。');
      try {
        const profile=await this.#profile(token);
        this.#session={token,expires,profile};
      } catch (err) {
        await this.#revoke(token);
        throw err;
      }
    });
  }
  async #revoke(token) {
    try {await request(this.origin,this.prefix+'/auth/logout',{method:'POST',token}); return true;} catch {return false;}
  }
  async logout() {
    return this.#exclusive(async () => {
      const token=this.#session?.token;
      this.#session=null;
      const revoked=token ? await this.#revoke(token) : false;
      this.#notice=revoked ? '已退出登录。' : '已在本机退出；未确认服务端撤销。';
      return {revoked};
    });
  }
  async runEmployeeSession() {
    await this.login();
    try {
      const {closed} = await this.enter();
      const failure = await closed;
      if (failure) throw new UserError(failure);
    } finally {
      // Even a failed native launch or stale marker must release our credential.
      const token = this.#session?.token;
      this.#session = null;
      if (token) await this.#revoke(token);
    }
  }
  async verifiedLaunch() {
    return this.#exclusive(() => this.#prepareLaunch());
  }
  async #prepareLaunch() {
      const session=this.#session;
      if (!session) throw new UserError('请先登录。');
      const profile=await this.#profile(session.token);
      if (Date.now() >= session.expires || profile.workspace_id !== session.profile.workspace_id) {
        this.#session=null;
        await this.#revoke(session.token);
        throw new UserError('当前身份已变化，请重新登录。');
      }
      const modelSession=await require('./model-session.cjs').acquireModel(this.origin,session.token,profile.workspace_id);
      this.#session.profile=profile;
      return {profile,modelSession,origin:this.origin};
  }
  async enter() {
    return this.#exclusive(async () => {
      const envelope=await this.#prepareLaunch();
      const {profile}=envelope;
      // Written before spawn: an unclean shell exit must not admit the next employee.
      fs.writeFileSync(this.marker,'', {flag:'wx',mode:0o600});
      let child;
      try {
        child=spawn(this.script,[profile.workspace_id],{cwd:path.dirname(this.script),stdio:['pipe','ignore','ignore'],
          env:{HOME:os.homedir(),PATH:'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',TMPDIR:os.tmpdir(),LANG:'en_US.UTF-8'}});
      } catch (err) {fs.unlinkSync(this.marker); throw err;}
      this.#child=child;
      let inputFailed=false;
      child.stdin.on('error',() => {inputFailed=true;});
      const closed = new Promise(resolve => child.once('close', code => {
        this.#child = null;
        let failure = code === 0 && !inputFailed ? null : '工作台未正常退出。请检查本机工作台安装。';
        try {fs.unlinkSync(this.marker);} catch {failure = '无法解除本机占用标记，请联系管理员。';}
        this.#notice = failure ?? '工作台已关闭。';
        resolve(failure);
      }));
      try {
        await once(child,'spawn');
      } catch (err) {
        await closed;
        throw err;
      }
      child.stdin.end(JSON.stringify(envelope));
      return {closed};
    });
  }
}
module.exports={Workbench};
