import { adminRequest } from './api/adminHttp';
export { AdminError, sessionToken, login, logout } from './api/adminHttp';

export interface Department { id: string; name: string; source?: 'local' | 'dingtalk' | 'unassigned' | 'unknown' }

export function departmentSource({source}: Department) {
  if (source === 'local') return '本地部门';
  if (source === 'dingtalk') return '钉钉部门';
  if (source === 'unassigned') return '系统预留';
  return '';
}
export interface Employee extends Department {
  department_id: string;
  department: string;
  status: string;
  verification_status?: 'pending' | 'verified';
}
export interface Roster { items: Employee[]; total: number; departments: Department[] }
export const PAGE_SIZE = 20;

export function departmentLabels(departments: Department[]) {
  const counts = new Map<string, number>();
  for (const {name} of departments) counts.set(name, (counts.get(name) ?? 0) + 1);
  return new Map(departments.map(row => {
    const detail = [departmentSource(row), row.id].filter(Boolean).join(' · ');
    return [row.id, counts.get(row.name) === 1 ? row.name : `${row.name}（${detail}）`];
  }));
}

const object = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null;
const department = (v: unknown): v is Department => object(v) && typeof v.id === 'string' && typeof v.name === 'string';
const employee = (v: unknown): v is Employee => object(v) && department(v) &&
  typeof v.department_id === 'string' && typeof v.department === 'string' && typeof v.status === 'string';

export async function createLocalDepartment(name: string, csrf: string, signal: AbortSignal) {
  const response = await adminRequest('departments', {method:'POST', body:{name}, csrf, signal});
  const row = await response.json();
  if (response.status !== 201 || !department(row) || row.source !== 'local' || row.name !== name) {
    throw new Error('Invalid department response');
  }
  return row;
}

export async function loadDepartments(signal: AbortSignal): Promise<Department[]> {
  const rows = await adminRequest('departments', {signal}).then(r => r.json());
  if (!object(rows) || !Array.isArray(rows.items) || !rows.items.every(department)) throw new Error('Invalid roster response');
  return rows.items;
}

export async function loadEmployees(page: number, signal: AbortSignal, pageSize = PAGE_SIZE): Promise<Pick<Roster, 'items' | 'total'>> {
  const rows = await adminRequest(`employees?page=${page}&page_size=${pageSize}`, {signal}).then(r => r.json());
  if (!object(rows) || !Array.isArray(rows.items) || !rows.items.every(employee) || typeof rows.total !== 'number' ||
    !Number.isSafeInteger(rows.total) || rows.total < 0) throw new Error('Invalid roster response');
  return {items: rows.items, total: rows.total};
}

export async function loadAllEmployees(signal: AbortSignal): Promise<Employee[]> {
  const employees = new Map<string, Employee>();
  const pageSize = 100;
  for (let page = 1; ; page++) {
    const roster = await loadEmployees(page, signal, pageSize);
    for (const employee of roster.items) employees.set(employee.id, employee);
    if (page * pageSize >= roster.total || roster.items.length < pageSize) break;
  }
  return [...employees.values()];
}

export async function loadRoster(page: number, signal: AbortSignal): Promise<Roster> {
  const [rows, departments] = await Promise.all([loadEmployees(page, signal), loadDepartments(signal)]);
  return {...rows, departments};
}
export async function addEmployee(body: {stable_user_id: string; name: string; department_id?: string}, csrf: string, signal?: AbortSignal) {
  const response = await adminRequest('employees', {method:'POST', body, csrf, signal});
  if (![200, 201].includes(response.status) || !employee(await response.json())) throw new Error('Invalid employee response');
  return response.status === 201;
}
export async function updateEmployee(id: string, body: {department_id: string} | {status: 'active'|'disabled'}, csrf: string, signal?: AbortSignal) {
  const response = await adminRequest(`employees/${encodeURIComponent(id)}`, {method:'PATCH', body, csrf, signal});
  const record = await response.json();
  if (response.status !== 200 || !employee(record) || record.id !== id) throw new Error('Invalid employee response');
}
