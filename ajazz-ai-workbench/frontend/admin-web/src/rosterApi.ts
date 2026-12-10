export interface Department { id: string; name: string }
export interface Employee extends Department {
  department_id: string;
  department: string;
  status: string;
  verification_status?: 'pending' | 'verified';
}
export interface Roster { items: Employee[]; total: number; departments: Department[] }
export const PAGE_SIZE = 20;

export class AdminError extends Error {
  constructor(readonly status: number, readonly unconfigured = false) { super('Admin request failed'); }
}
const object = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null;
const department = (v: unknown): v is Department => object(v) && typeof v.id === 'string' && typeof v.name === 'string';
const employee = (v: unknown): v is Employee => object(v) && department(v) &&
  typeof v.department_id === 'string' && typeof v.department === 'string' && typeof v.status === 'string';

// Only same-origin admin routes receive the admin cookie and CSRF header. Never use workbench credentials.
async function request(path: string, method = 'GET', body?: object, csrf?: string, signal?: AbortSignal) {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body) headers['Content-Type'] = 'application/json';
  if (csrf) headers['X-CSRF-Token'] = csrf;
  const result = await fetch(`/api/admin/${path}`, { method, headers, body: body && JSON.stringify(body),
    credentials: 'same-origin', mode: 'same-origin', cache: 'no-store', redirect: 'error', signal });
  if (!result.ok) {
    const error = await result.json().catch(() => null);
    throw new AdminError(result.status, result.status === 503 && error?.error?.code === 'admin_not_configured');
  }
  return result;
}
async function readToken(response: Response): Promise<string> {
  const data = await response.json();
  if (!object(data) || typeof data.csrf_token !== 'string' || !data.csrf_token.trim()) throw new Error('Invalid admin session');
  return data.csrf_token;
}
export const sessionToken = async (signal?: AbortSignal) => readToken(await request('auth/me', 'GET', undefined, undefined, signal));
export const login = async (username: string, password: string) => readToken(await request('auth/login', 'POST', {username,password}));
export const logout = async (csrf: string) => { await request('auth/logout','POST',undefined,csrf); };
export async function loadRoster(page: number, signal: AbortSignal): Promise<Roster> {
  const [rows, deps] = await Promise.all([
    request(`employees?page=${page}&page_size=${PAGE_SIZE}`, 'GET', undefined, undefined, signal).then(r => r.json()),
    request('departments', 'GET', undefined, undefined, signal).then(r => r.json()),
  ]);
  if (!object(rows) || !Array.isArray(rows.items) || !rows.items.every(employee) || typeof rows.total !== 'number' ||
    !Number.isSafeInteger(rows.total) || rows.total < 0 || !object(deps) || !Array.isArray(deps.items) || !deps.items.every(department)) throw new Error('Invalid roster response');
  return {items:rows.items, total:rows.total, departments:deps.items};
}
export async function addEmployee(body: {stable_user_id: string; name: string; department_id?: string}, csrf: string) {
  const response = await request('employees', 'POST', body, csrf);
  if (![200, 201].includes(response.status) || !employee(await response.json())) throw new Error('Invalid employee response');
  return response.status === 201;
}
export async function updateEmployee(id: string, body: {department_id: string} | {status: 'active'|'disabled'}, csrf: string) {
  const response = await request(`employees/${encodeURIComponent(id)}`, 'PATCH', body, csrf);
  const record = await response.json();
  if (response.status !== 200 || !employee(record) || record.id !== id) throw new Error('Invalid employee response');
}
