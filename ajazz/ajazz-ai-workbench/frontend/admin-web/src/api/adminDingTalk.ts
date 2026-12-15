import { adminRequest } from './adminHttp';

const path = 'auth/dingtalk/';
export const scanWindowSeconds = 120;

export async function startDingTalk(signal: AbortSignal) {
  const response = await adminRequest(path + 'start', {method:'POST', signal, knownErrorCode:'dingtalk_not_configured'});
  const data = await response.json();
  if (typeof data?.authorization_url !== 'string' || data.expires_in !== scanWindowSeconds) {
    throw new Error('Invalid administrator DingTalk response');
  }
  const url = new URL(data.authorization_url);
  const callback = new URL('/api/admin/auth/dingtalk/callback', window.location.origin);
  if (url.origin !== 'https://login.dingtalk.com' || url.pathname !== '/oauth2/auth' ||
      url.username || url.password || url.hash ||
      url.searchParams.getAll('redirect_uri').length !== 1 || url.searchParams.get('redirect_uri') !== callback.href) {
    throw new Error('Invalid administrator DingTalk destination');
  }
  return url.href;
}

export async function cancelDingTalk(signal: AbortSignal) {
  const response = await adminRequest(path + 'cancel', {method:'POST', signal});
  if (response.status !== 204) throw new Error('Invalid administrator DingTalk cancellation response');
}
