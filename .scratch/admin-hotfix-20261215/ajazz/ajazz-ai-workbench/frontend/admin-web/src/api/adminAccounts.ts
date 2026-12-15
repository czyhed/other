import {adminRequest} from './adminHttp';

export const accountPageSize = 10;
export const lastAccountPage = (total: number) => Math.min(10_000, Math.max(1, Math.ceil(total / accountPageSize)));
export const accountUsernamePattern = '[a-z0-9][a-z0-9_.\\-]{0,127}';
const username = new RegExp(`^${accountUsernamePattern}$`);
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export type AdminAccount = {id: string; username: string; enabled: boolean; dingtalk_bound: boolean; generation: number};
export type AdminAccountPage = {items: AdminAccount[]; total: number};

function account(value: unknown): AdminAccount {
  if (!value || typeof value !== 'object') throw new Error('Invalid admin account response');
  const row = value as Record<string, unknown>;
  if (typeof row.id !== 'string' || !uuid.test(row.id) || typeof row.username !== 'string' || !username.test(row.username) ||
      row.role !== 'admin' || typeof row.enabled !== 'boolean' || typeof row.dingtalk_bound !== 'boolean' ||
      typeof row.generation !== 'number' || !Number.isSafeInteger(row.generation) || row.generation < 1) {
    throw new Error('Invalid admin account response');
  }
  // Keep only the fields this interface exposes. Never pass through extra response data.
  return {id: row.id, username: row.username, enabled: row.enabled, dingtalk_bound: row.dingtalk_bound, generation: row.generation};
}

async function listAdminAccounts(page: number, signal: AbortSignal): Promise<AdminAccountPage> {
  const data = await adminRequest(`accounts?page=${page}&page_size=${accountPageSize}`, {signal})
    .then(response => response.json());
  if (!Array.isArray(data?.items) || !Number.isSafeInteger(data.total) || data.total < 0) {
    throw new Error('Invalid admin account list');
  }
  return {items: data.items.map(account), total: data.total};
}

export async function loadAdminAccountPage(requested: number, signal: AbortSignal, createdId?: string) {
  const first = await listAdminAccounts(requested, signal);
  const last = lastAccountPage(first.total);
  const current = Math.min(requested, last);
  const value = current === requested ? first : await listAdminAccounts(current, signal);
  // The server orders by username. Only its pages establish the new account's position.
  if (createdId && !value.items.some(row => row.id === createdId)) {
    for (let page = 1; page <= last; page++) {
      if (page === current) continue;
      const candidate = await listAdminAccounts(page, signal);
      if (candidate.items.some(row => row.id === createdId)) return {page, value: candidate};
    }
    throw new Error('Created admin account missing from list');
  }
  return {page: current, value};
}

export async function createAdminAccount(username: string, password: string, csrf: string, signal: AbortSignal) {
  const response = await adminRequest('accounts', {method: 'POST', csrf, signal, body: {username, password}});
  const saved = account(await response.json());
  if (saved.username !== username) throw new Error('Invalid admin account write response');
  return saved;
}

async function changeAccount(target: AdminAccount, suffix: string, method: string, input: object, csrf: string, signal: AbortSignal) {
  const response = await adminRequest(`accounts/${encodeURIComponent(target.id)}${suffix}`, {
    method, csrf, signal, knownErrorCode: 'stale_generation', body: {...input, expected_generation: target.generation},
  });
  const saved = account(await response.json());
  if (saved.id !== target.id || saved.username !== target.username || saved.generation <= target.generation) {
    throw new Error('Invalid admin account write response');
  }
  return saved;
}

export async function setAdminAccountEnabled(target: AdminAccount, enabled: boolean, csrf: string, signal: AbortSignal) {
  const saved = await changeAccount(target, '', 'PATCH', {enabled}, csrf, signal);
  if (saved.enabled !== enabled) throw new Error('Invalid admin account status response');
  return saved;
}

export function resetAdminAccountCredential(target: AdminAccount, password: string, csrf: string, signal: AbortSignal) {
  return changeAccount(target, '/reset-credential', 'POST', {password}, csrf, signal);
}

export async function setAdminAccountDingTalk(target: AdminAccount, stableUserId: string | null, csrf: string, signal: AbortSignal) {
  const saved = await changeAccount(target, '/dingtalk', 'PUT', {stable_user_id: stableUserId}, csrf, signal);
  if (saved.dingtalk_bound !== (stableUserId !== null)) throw new Error('Invalid admin account binding response');
  return saved;
}
