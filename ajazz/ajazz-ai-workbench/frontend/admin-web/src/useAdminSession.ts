import { useCallback, useEffect, useRef, useState } from 'react';
import { AdminError, verifySession, login as logIn, logout as logOut } from './api/adminHttp';

export type ReadyAdminSession = {kind: 'ready'; csrf: string; isSuperadmin: boolean; signal: AbortSignal};
type Session = {kind: 'checking'|'guest'|'forbidden'|'unconfigured'|'unavailable'|'loggingIn'|'loggingOut'} |
  ReadyAdminSession;
function denied(error: unknown): Session {
  if (error instanceof AdminError) {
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
  const actionInFlight = useRef(false);
  const lease = useRef<AbortController>(null);
  useEffect(() => {
    const controller = new AbortController();
    lease.current = controller;
    verifySession(controller.signal).then(verified => {
      if (!controller.signal.aborted) setSession({kind:'ready', ...verified, signal: controller.signal});
    }).catch(error => { if (!controller.signal.aborted) setSession(denied(error)); });
    return () => controller.abort();
  }, [attempt]);
  const recheck = () => {
    lease.current?.abort();
    setSession({kind:'checking'}); setNotice(''); setAttempt(n => n+1);
  };
  const showExpired = useCallback(() => {
    setSession({kind:'guest'}); setNotice('管理会话已过期，请重新登录。');
  }, []);
  const expire = useCallback(() => {
    if (session.kind !== 'ready' || session.signal.aborted) return;
    lease.current?.abort();
    showExpired();
  }, [session, showExpired]);
  const login = async (username: string, password: string) => {
    if (session.kind !== 'guest' || actionInFlight.current) return;
    actionInFlight.current = true;
    setNotice(''); setSession({kind:'loggingIn'});
    try {
      await logIn(username, password);
      recheck();
    } catch (error) {
      if (error instanceof AdminError && error.status === 422) {
        setSession({kind:'guest'});
        setNotice('请核对管理员账号和密码格式后重试。');
      } else {
        const state = denied(error); setSession(state);
        if (state.kind === 'guest') setNotice('管理员账号或密码不正确。');
      }
    } finally { actionInFlight.current = false; }
  };
  const logout = async () => {
    if (session.kind !== 'ready' || session.signal.aborted || actionInFlight.current) return;
    actionInFlight.current = true;
    lease.current?.abort();
    setNotice(''); setSession({kind:'loggingOut'});
    try {
      await logOut(session.csrf);
      setSession({kind:'guest'});
    } catch (error) {
      if (error instanceof AdminError && error.status === 401) { showExpired(); return; }
      // Never claim that the server-side cookie was invalidated on a failed logout.
      setSession({kind:'checking'}); setNotice('退出未确认，请在会话校验后重试。'); setAttempt(n => n+1);
    } finally { actionInFlight.current = false; }
  };
  return {session, notice, recheck, expire, login, logout};
}
export type AdminAuth = ReturnType<typeof useAdminSession>;
