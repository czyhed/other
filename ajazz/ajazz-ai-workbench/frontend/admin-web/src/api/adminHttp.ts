export class AdminError extends Error {
  constructor(readonly status: number, readonly unconfigured = false, readonly code?: string) {
    super('Admin request failed');
  }
}

type AdminRequestOptions = {
  method?: string;
  body?: object;
  csrf?: string;
  signal?: AbortSignal;
  /** Expose only this caller-supplied code when it matches the error response. */
  knownErrorCode?: string;
};

// `path` is relative to /api/admin/. Workbench credentials and redirects are never used.
export async function adminRequest(path: string, {method = 'GET', body, csrf, signal, knownErrorCode}: AdminRequestOptions = {}) {
  const prefix = '/api/admin/';
  const url = new URL(prefix + path, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith(prefix) || url.hash) {
    throw new Error('Invalid admin request path');
  }
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (csrf) headers['X-CSRF-Token'] = csrf;
  const response = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin', mode: 'same-origin', cache: 'no-store', redirect: 'error', signal });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const code = error?.error?.code;
    throw new AdminError(response.status, response.status === 503 && code === 'admin_not_configured',
      code === knownErrorCode ? knownErrorCode : undefined);
  }
  return response;
}

function csrfToken(data: {csrf_token?: unknown} | null): string {
  if (typeof data?.csrf_token !== 'string' || !data.csrf_token.trim()) throw new Error('Invalid admin session');
  return data.csrf_token;
}

const readToken = (response: Response) => response.json().then(csrfToken);

export async function verifySession(signal: AbortSignal) {
  const data = await adminRequest('auth/me', {signal}).then(response => response.json());
  // Only this endpoint can confirm access to account management. Legacy sessions can use business pages.
  return {csrf: csrfToken(data), isSuperadmin: data.role === 'superadmin',
    canManageSkills: data.role === 'admin' || data.role === 'superadmin'};
}

export const sessionToken = (signal?: AbortSignal) => adminRequest('auth/me', {signal}).then(readToken);
export const login = (username: string, password: string) =>
  adminRequest('auth/login', {method:'POST', body:{username, password}}).then(readToken);
export async function logout(csrf: string) {
  const response = await adminRequest('auth/logout', {method:'POST', csrf});
  if (response.status !== 204) throw new Error('Invalid admin logout response');
}
