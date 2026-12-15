import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Icon } from '@ajazz/ui';
import type { AdminAuth } from '../useAdminSession';
import mark from './ajazz-mark-login.png';

const dateFormat = new Intl.DateTimeFormat('zh-CN', {month:'long', day:'numeric', weekday:'long'});
const timeFormat = new Intl.DateTimeFormat('zh-CN', {hour:'2-digit', minute:'2-digit', hourCycle:'h23'});

function LoginClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <time className="login-clock" dateTime={now.toISOString()}>
    <span>{dateFormat.format(now)}</span><strong>{timeFormat.format(now)}</strong>
  </time>;
}

const tabs = [{id:'account', label:'账号登录'}, {id:'qr', label:'钉钉扫码'}] as const;
type LoginTab = (typeof tabs)[number]['id'];
const scanFailures = {
  denied:'钉钉扫码未获后台登录权限',
  expired:'钉钉扫码已过期',
  unavailable:'钉钉扫码暂不可用',
};
const scanMessages: Record<AdminAuth['scanStatus'], string> = {
  idle:'使用已获后台登录权限的钉钉账号扫码。',
  starting:'正在发起钉钉扫码，请稍候…',
  canceling:'正在取消钉钉扫码…',
  canceled:'已取消钉钉扫码。',
  cancelFailed:'未能确认取消钉钉扫码，请重新发起或使用管理员账号登录。',
  redirecting:'正在前往钉钉授权页面…',
  verifying:'正在校验管理会话…',
  denied:`${scanFailures.denied}，请联系管理员。`,
  expired:`${scanFailures.expired}，请重新发起。`,
  limited:'发起钉钉扫码过于频繁，请稍后重试。',
  unavailable:`${scanFailures.unavailable}，请稍后重试。`,
  unconfigured:'钉钉扫码未配置，请使用管理员账号登录。',
  unverified:'未能确认钉钉扫码的管理会话，请重新发起。',
};

export function LoginPage({auth, onLogin}: {auth: AdminAuth; onLogin: AdminAuth['login']}) {
  const [tab, setTab] = useState<LoginTab>(() => auth.scanStatus === 'idle' ? 'account' : 'qr');
  const [passwordVisible, setPasswordVisible] = useState(false);
  const passwordInput = useRef<HTMLInputElement>(null);
  const kind = auth.session.kind;
  const busy = kind === 'loggingIn';
  const canLogin = kind === 'guest' || busy;
  const {scanStatus} = auth;
  const cancelAction = scanStatus === 'starting' || scanStatus === 'canceling';
  const scanBusy = cancelAction || scanStatus === 'redirecting';
  const accountNotice = scanStatus === 'canceling' || scanStatus === 'canceled' || scanStatus === 'cancelFailed';

  const notice = useRef<HTMLParagraphElement>(null);
  const retryInput = useRef<HTMLInputElement | null>(null);
  useLayoutEffect(() => {
    if (!notice.current) return;
    // Disabling the submit button can leave keyboard focus on the document.
    if (document.activeElement === document.body) retryInput.current?.focus({preventScroll: true});
    retryInput.current = null;
    notice.current.scrollIntoView({block: 'nearest'});
  }, [auth.notice]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || scanBusy) return;
    const fields = new FormData(event.currentTarget);
    const username = String(fields.get('username') ?? '').trim();
    retryInput.current = username ? passwordInput.current : event.currentTarget.querySelector<HTMLInputElement>('[name=username]');
    setPasswordVisible(false);
    await onLogin(username, String(fields.get('password') ?? ''));
    if (passwordInput.current) passwordInput.current.value = '';
  }

  function selectTab(next: LoginTab) {
    setTab(next);
    setPasswordVisible(false);
    if (next === 'account') auth.cancelScan();
    else if (tab !== 'qr') void auth.startScan();
  }

  function moveTab(event: KeyboardEvent<HTMLDivElement>) {
    if (busy || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'account' : event.key === 'End' ? 'qr' : tab === 'account' ? 'qr' : 'account';
    selectTab(next);
    event.currentTarget.querySelector<HTMLButtonElement>(`#login-tab-${next}`)?.focus();
  }

  return <main className="login-page">
    <header className="login-header">
      <span className="login-wordmark"><img src={mark} alt="" width="31" height="34" />AJAZZ</span>
      <span>
        <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
          <circle cx="8" cy="5" r="3" />
          <path d="M6 7.5A4 4 0 0 0 2 11.5v1A1.5 1.5 0 0 0 3.5 14h9a1.5 1.5 0 0 0 1.5-1.5v-1a4 4 0 0 0-4-4M8 8v2" />
        </svg>
        AI 管理后台
      </span>
    </header>
    <div className="login-content">
      <LoginClock />
      <section className="login-card" aria-label="管理员登录">
        <div className="login-emblem"><img src={mark} alt="" width="54" height="60" /></div>
        <h1>AJAZZ</h1>
        {canLogin ? <>
          <div className="login-tabs" role="tablist" aria-label="登录方式" onKeyDown={moveTab}>
            {tabs.map(({id, label}) => <button key={id} type="button" role="tab" id={`login-tab-${id}`}
              aria-selected={tab === id} aria-controls={`login-panel-${id}`} tabIndex={tab === id ? 0 : -1}
              disabled={busy} onClick={() => selectTab(id)}>{label}</button>)}
          </div>
          <div role="tabpanel" id="login-panel-account" aria-labelledby="login-tab-account" hidden={tab !== 'account'}>
            <form className="login-form" onSubmit={submit} aria-label="管理员登录" aria-busy={busy}>
              <label className="login-field">
                <svg aria-hidden="true" viewBox="0 0 18 18" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
                  <circle cx="9" cy="6" r="3.5" /><path d="M3 15.5a6 6 0 0 1 12 0" />
                </svg>
                <input name="username" aria-label="管理员账号" placeholder="输入管理员账号" autoComplete="username"
                  required maxLength={128} readOnly={busy} spellCheck={false} autoCapitalize="none" />
              </label>
              <div className="login-field">
                <svg aria-hidden="true" viewBox="0 0 18 18" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
                  <rect x="3.5" y="7.5" width="11" height="8.5" rx="2" />
                  <path d="M5.5 7.5v-2a3.5 3.5 0 0 1 7 0v2M9 11v1.5" />
                </svg>
                <input ref={passwordInput} name="password" aria-label="密码" type={passwordVisible ? 'text' : 'password'}
                  placeholder="输入密码" autoComplete="current-password" required maxLength={256} readOnly={busy} />
                <button className="login-visibility" type="button" disabled={busy} onClick={() => setPasswordVisible(visible => !visible)}>
                  <span className="login-sr-only">{passwordVisible ? '隐藏密码' : '显示密码'}</span>
                  <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.6">
                    <path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>
                    {passwordVisible && <path d="m4 20 16-16"/>}
                  </svg>
                </button>
              </div>
              <button className="login-action" type="submit" disabled={busy || scanBusy}>
                {busy ? '正在登录…' : <>进入工作台 <Icon name="arrow" size={19} strokeWidth={2.2} /></>}
              </button>
            </form>
            {tab === 'account' && accountNotice && <p className="login-notice" role="status">{scanMessages[scanStatus]}</p>}
          </div>
          <div className="login-qr" role="tabpanel" id="login-panel-qr" aria-labelledby="login-tab-qr" hidden={tab !== 'qr'} tabIndex={0}>
            <p role="status">{scanMessages[scanStatus]}</p>
            {scanStatus !== 'redirecting' && <button className="login-action" type="button"
              aria-disabled={scanStatus === 'canceling'} onClick={cancelAction ? auth.cancelScan : auth.startScan}>
              {cancelAction ? '取消扫码' : scanStatus === 'idle' ? '发起扫码' : '重试扫码'}
            </button>}
          </div>
        </> : <div className="login-state">
          {kind === 'checking' || kind === 'loggingOut' ? (
            <p role="status">{kind === 'checking' ? '正在校验管理会话…' : '正在退出登录…'}</p>
          ) : auth.session.kind === 'existingSession' ? <>
            <p role="status">{scanFailures[auth.session.scanFailure]}。当前浏览器已有管理会话。</p>
            <button className="login-action" type="button" onClick={auth.recheck}>继续使用当前会话</button>
          </> : <>
            <p role="status">{kind === 'unconfigured' ? '管理员登录未配置，请联系部署管理员。' : kind === 'forbidden' ? '无权限访问管理后台，请联系管理员。' : '管理服务暂不可用，未能确认管理会话。'}</p>
            <button className="login-action" type="button" onClick={auth.recheck}>重试</button>
          </>}
        </div>}
        {auth.notice && <p ref={notice} className="login-notice" role="alert">{auth.notice}</p>}
      </section>
    </div>
  </main>;
}
