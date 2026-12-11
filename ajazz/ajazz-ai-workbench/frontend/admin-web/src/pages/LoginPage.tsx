import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Icon } from '@ajazz/ui';
import type { AdminAuth } from '../useAdminSession';
import mark from './ajazz-mark.png';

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

export function LoginPage({auth, onLogin}: {auth: AdminAuth; onLogin: AdminAuth['login']}) {
  const [tab, setTab] = useState<LoginTab>('account');
  const [passwordVisible, setPasswordVisible] = useState(false);
  const passwordInput = useRef<HTMLInputElement>(null);
  const kind = auth.session.kind;
  const busy = kind === 'loggingIn';
  const canLogin = kind === 'guest' || busy;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setPasswordVisible(false);
    await onLogin(String(fields.get('username') ?? '').trim(), String(fields.get('password') ?? ''));
    if (passwordInput.current) passwordInput.current.value = '';
  }

  function moveTab(event: KeyboardEvent<HTMLDivElement>) {
    if (busy || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'account' : event.key === 'End' ? 'qr' : tab === 'account' ? 'qr' : 'account';
    setTab(next);
    setPasswordVisible(false);
    event.currentTarget.querySelector<HTMLButtonElement>(`#login-tab-${next}`)?.focus();
  }

  return <main className="login-page">
    <header className="login-header">
      <span className="login-wordmark"><img src={mark} alt="" width="31" height="34" />AJAZZ</span>
      <span><Icon name="lock" size={16} />AI 管理后台</span>
    </header>
    <div className="login-content">
      <LoginClock />
      <section className="login-card" aria-label="管理员登录">
        <div className="login-emblem"><img src={mark} alt="" width="54" height="60" /></div>
        <h1>AJAZZ</h1>
        <p className="login-tagline">美好的创作，从这里开始。</p>
        {canLogin ? <>
          <div className="login-tabs" role="tablist" aria-label="登录方式" onKeyDown={moveTab}>
            {tabs.map(({id, label}) => <button key={id} type="button" role="tab" id={`login-tab-${id}`}
              aria-selected={tab === id} aria-controls={`login-panel-${id}`} tabIndex={tab === id ? 0 : -1}
              disabled={busy} onClick={() => { setTab(id); setPasswordVisible(false); }}>{label}</button>)}
          </div>
          <div role="tabpanel" id="login-panel-account" aria-labelledby="login-tab-account" hidden={tab !== 'account'}>
            <form className="login-form" onSubmit={submit} aria-label="管理员登录" aria-busy={busy}>
              <label className="login-field"><Icon name="users" size={17} />
                <input name="username" aria-label="管理员账号" placeholder="输入管理员账号" autoComplete="username"
                  required maxLength={128} readOnly={busy} spellCheck={false} autoCapitalize="none" />
              </label>
              <div className="login-field"><Icon name="lock" size={18} />
                <input ref={passwordInput} name="password" aria-label="密码" type={passwordVisible ? 'text' : 'password'}
                  placeholder="输入密码" autoComplete="current-password" required maxLength={256} readOnly={busy} />
                <button className="login-visibility" type="button" disabled={busy} onClick={() => setPasswordVisible(visible => !visible)}>
                  <span className="login-sr-only">{passwordVisible ? '隐藏密码' : '显示密码'}</span>
                  <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.6">
                    <path d="M2 12s3.4-6 10-6 10 6 10 6-3.4 6-10 6-10-6-10-6Z"/><circle cx="12" cy="12" r="2.6"/>
                    {passwordVisible && <path d="m4 20 16-16"/>}
                  </svg>
                </button>
              </div>
              <button className="login-action" type="submit" disabled={busy}>
                {busy ? '正在登录…' : <>进入工作台 <Icon name="arrow" size={17} /></>}
              </button>
            </form>
          </div>
          <div className="login-qr" role="tabpanel" id="login-panel-qr" aria-labelledby="login-tab-qr" hidden={tab !== 'qr'} tabIndex={0}>
            <p>钉钉扫码暂未开放。请使用管理员账号登录。</p>
          </div>
        </> : <div className="login-state">
          {kind === 'checking' || kind === 'loggingOut' ? <p role="status">{kind === 'checking' ? '正在校验管理会话…' : '正在退出登录…'}</p> : <>
            <p role="status">{kind === 'unconfigured' ? '管理员登录未配置，请联系部署管理员。' : kind === 'forbidden' ? '无权限访问管理后台，请联系管理员。' : '管理服务暂不可用，未能确认管理会话。'}</p>
            <button className="login-action" type="button" onClick={auth.recheck}>重试</button>
          </>}
        </div>}
        {auth.notice && <p className="login-notice" role="alert">{auth.notice}</p>}
      </section>
    </div>
  </main>;
}
