import { useCallback, useEffect, useRef, useState } from 'react';
import { AdminError, verifySession, login as logIn, logout as logOut } from './api/adminHttp';
import { cancelDingTalk, scanWindowSeconds, startDingTalk } from './api/adminDingTalk';

type ScanFailure = 'denied'|'expired'|'unavailable';
type ScanStatus = ScanFailure|'idle'|'starting'|'canceling'|'canceled'|'cancelFailed'|'redirecting'|
  'verifying'|'limited'|'unconfigured'|'unverified';
type PendingScan = {controller: AbortController; intent: 'start'|'cancel'|'redirect'};

function readScanResult(): 'idle'|'verifying'|ScanFailure {
  const result = new URLSearchParams(window.location.search).get('dingtalk');
  if (result === 'success') return 'verifying';
  if (result === 'denied' || result === 'expired' || result === 'unavailable') return result;
  return 'idle';
}

export type ReadyAdminSession = {kind: 'ready'; csrf: string; isSuperadmin: boolean; canManageSkills: boolean; signal: AbortSignal};
type Session = {kind: 'checking'|'guest'|'forbidden'|'unconfigured'|'unavailable'|'loggingIn'|'loggingOut'} |
  {kind: 'existingSession'; scanFailure: ScanFailure} | ReadyAdminSession;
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
  const [attempt, setAttempt] = useState(() => ({scanResult: readScanResult()}));
  const [scanStatus, setScanStatus] = useState<ScanStatus>(attempt.scanResult);
  const actionInFlight = useRef(false);
  const lease = useRef<AbortController>(null);
  const scan = useRef<PendingScan>(null);
  useEffect(() => {
    function discardScan() {
      const pending = scan.current;
      scan.current = null;
      pending?.controller.abort();
      return pending;
    }
    function onPageHide() {
      const pending = discardScan();
      if (pending) setScanStatus(pending.intent === 'cancel' ? 'cancelFailed' : 'expired');
    }
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      discardScan();
    };
  }, []);
  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.has('dingtalk')) {
      url.searchParams.delete('dingtalk');
      window.history.replaceState(window.history.state, '', url);
    }
    const controller = new AbortController();
    lease.current = controller;
    verifySession(controller.signal).then(verified => {
      if (controller.signal.aborted) return;
      // A failed scan may have returned after another tab signed in. Don't use its session silently.
      if (attempt.scanResult !== 'idle' && attempt.scanResult !== 'verifying') {
        setSession({kind:'existingSession', scanFailure:attempt.scanResult});
        return;
      }
      setScanStatus('idle');
      setSession({kind:'ready', ...verified, signal: controller.signal});
    }).catch(error => {
      if (controller.signal.aborted) return;
      setSession(denied(error));
      setScanStatus(status => status === 'verifying' ? 'unverified' : status);
    });
    return () => controller.abort();
  }, [attempt]);
  const startScan = async () => {
    if (session.kind !== 'guest' || actionInFlight.current || scan.current) return;
    const pending: PendingScan = {controller: new AbortController(), intent: 'start'};
    scan.current = pending;
    setNotice('');
    setScanStatus('starting');
    const duration = scanWindowSeconds * 1000;
    const deadline = performance.now() + duration;
    const timer = window.setTimeout(() => pending.controller.abort(), duration);
    const {signal} = pending.controller;
    let result: ScanStatus = 'unavailable';
    let startConfirmed = false;
    try {
      try {
        const url = await startDingTalk(signal);
        startConfirmed = true;
        if (signal.aborted || performance.now() >= deadline) {
          result = 'expired';
        } else if (pending.intent === 'start') {
          pending.intent = 'redirect';
          setScanStatus('redirecting');
          window.location.replace(url);
          return;
        }
      } catch (error) {
        startConfirmed = error instanceof AdminError;
        if (signal.aborted) result = 'expired';
        else if (error instanceof AdminError && error.status === 429) result = 'limited';
        else if (error instanceof AdminError && error.status === 503 && error.code === 'dingtalk_not_configured') {
          result = 'unconfigured';
        }
      }
      if (scan.current !== pending) return;
      if (pending.intent === 'cancel') {
        // The start response may carry a new browser cookie. Wait for it before canceling.
        try {
          await cancelDingTalk(signal);
          result = startConfirmed ? 'canceled' : 'cancelFailed';
        } catch {
          result = 'cancelFailed';
        }
      }
      if (scan.current === pending) {
        scan.current = null;
        setScanStatus(result);
      }
    } finally {
      window.clearTimeout(timer);
    }
  };
  const cancelScan = () => {
    if (scan.current?.intent !== 'start') return;
    scan.current.intent = 'cancel';
    setScanStatus('canceling');
  };
  const recheck = () => {
    lease.current?.abort();
    setSession({kind:'checking'}); setNotice('');
    // A retry of an inconclusive /me must retain the original callback outcome.
    setAttempt({scanResult: session.kind === 'existingSession' || session.kind === 'guest' ? 'idle' : attempt.scanResult});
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
    if (session.kind !== 'guest' || actionInFlight.current || scan.current) return;
    actionInFlight.current = true;
    setNotice(''); setScanStatus('idle'); setSession({kind:'loggingIn'});
    try {
      await logIn(username, password);
      recheck();
    } catch (error) {
      if (error instanceof AdminError && (error.status === 422 || error.status === 429)) {
        setSession({kind:'guest'});
        setNotice(error.status === 429 ? '账号登录过于频繁，请稍后重试。' : '请核对管理员账号和密码格式后重试。');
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
      setSession({kind:'checking'}); setNotice('退出未确认，请在会话校验后重试。'); setAttempt({scanResult:'idle'});
    } finally { actionInFlight.current = false; }
  };
  return {session, notice, recheck, expire, login, logout, scanStatus, startScan, cancelScan};
}
export type AdminAuth = ReturnType<typeof useAdminSession>;
