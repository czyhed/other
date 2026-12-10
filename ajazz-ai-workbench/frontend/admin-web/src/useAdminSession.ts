import { useCallback, useEffect, useState } from 'react';
import * as api from './rosterApi';

type Session = { kind: 'checking'|'guest'|'forbidden'|'unconfigured'|'unavailable'|'loggingIn' } |
  { kind: 'ready'|'loggingOut'; csrf: string };
function denied(error: unknown): Session {
  if (error instanceof api.AdminError) {
    if (error.status === 401) return { kind: 'guest' };
    if (error.status === 403) return { kind: 'forbidden' };
    if (error.unconfigured) return { kind: 'unconfigured' };
  }
  return { kind: 'unavailable' };
}
export function useAdminSession() {
  const [session, setSession] = useState<Session>({kind: 'checking'});
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api.sessionToken(controller.signal).then(csrf => {
      if (!controller.signal.aborted) setSession({kind:'ready', csrf});
    }).catch(error => { if (!controller.signal.aborted) setSession(denied(error)); });
    return () => controller.abort();
  }, [attempt]);
  const recheck = () => { setSession({kind:'checking'}); setNotice(''); setAttempt(n => n+1); };
  const expire = useCallback(() => { setSession({kind:'guest'}); setNotice('管理会话已过期，请重新登录。'); }, []);
  const login = async (username: string, password: string) => {
    setNotice(''); setSession({kind:'loggingIn'});
    try { setSession({kind:'ready', csrf: await api.login(username,password)}); }
    catch (error) {
      const state = denied(error); setSession(state);
      if (state.kind === 'guest') setNotice('管理员账号或密码不正确。');
    }
  };
  const logout = async () => {
    if (session.kind !== 'ready') return;
    setNotice(''); setSession({ ...session, kind:'loggingOut' });
    try { await api.logout(session.csrf); setSession({kind:'guest'}); }
    catch (error) {
      if (error instanceof api.AdminError && error.status === 401) { expire(); return; }
      // Never claim that the server-side cookie was invalidated on a failed logout.
      setSession({kind:'checking'}); setNotice('退出未确认，请在会话校验后重试。'); setAttempt(n => n+1);
    }
  };
  return {session, notice, recheck, expire, login, logout};
}
export type AdminAuth = ReturnType<typeof useAdminSession>;
