import { adminRequest } from './adminHttp';
import type { Department } from '../rosterApi';

export type CompanySkill = {
  id: string;
  skill_name: string;
  version: string;
  department_ids: string[];
  status: 'published' | 'withdrawn';
  published_at: string;
};

const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
export const versionPattern = /^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/;
export const maxSkillPackageBytes = 4 * 1024 * 1024;
export const maxSkillDepartments = 200;
export const signingNotConfigured = 'skill_signing_not_configured';
const isId = (value: unknown): value is string => typeof value === 'string' && uuid.test(value);
const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null;

function skill(value: unknown): CompanySkill {
  if (!isRecord(value)) throw new Error('Invalid company skill response');
  const {id, skill_name, version, department_ids, status, published_at} = value;
  if (!isId(id) || typeof skill_name !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(skill_name) ||
    typeof version !== 'string' || !versionPattern.test(version) || !Array.isArray(department_ids) ||
    !department_ids.every(isId) || (status !== 'published' && status !== 'withdrawn') ||
    typeof published_at !== 'string' || !Number.isFinite(Date.parse(published_at))) {
    throw new Error('Invalid company skill response');
  }
  return {id, skill_name, version, department_ids, status, published_at};
}

async function items(path: string, signal: AbortSignal): Promise<unknown[]> {
  const data: unknown = await adminRequest(path, {signal}).then(response => response.json());
  if (!isRecord(data) || !Array.isArray(data.items)) throw new Error('Invalid admin list response');
  return data.items;
}

export async function loadSkills(signal: AbortSignal): Promise<CompanySkill[]> {
  return (await items('skills', signal)).map(skill);
}

export async function publishSkill(file: File, version: string, departmentIds: string[], csrf: string, signal: AbortSignal) {
  const packageBase64 = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    const readError = () => reject(new Error('Could not read Skill ZIP'));
    reader.onerror = readError;
    reader.onabort = readError;
    reader.onload = () => {
      const data = reader.result;
      if (typeof data !== 'string' || !data.includes(',')) readError();
      else resolve(data.slice(data.indexOf(',') + 1));
    };
    reader.readAsDataURL(file);
  });
  signal.throwIfAborted();
  const response = await adminRequest('skills', {
    method: 'POST', csrf, signal, knownErrorCode: signingNotConfigured,
    body: {package_base64: packageBase64, version, department_ids: departmentIds},
  });
  if (response.status !== 201) throw new Error('Invalid publish status');
  const release = skill(await response.json());
  const returned = new Set(release.department_ids);
  if (release.status !== 'published' || release.version !== version ||
    release.department_ids.length !== departmentIds.length || !departmentIds.every(id => returned.has(id))) {
    throw new Error('Invalid published release');
  }
}

export async function withdrawSkill(id: string, csrf: string, signal: AbortSignal) {
  const response = await adminRequest(`skills/${encodeURIComponent(id)}/withdraw`, {method: 'POST', csrf, signal});
  if (response.status !== 200) throw new Error('Invalid withdrawal status');
  const release = skill(await response.json());
  if (release.status !== 'withdrawn' || release.id !== id) throw new Error('Invalid withdrawn release');
}

export async function loadSkillDepartments(signal: AbortSignal): Promise<Department[]> {
  return (await items('departments', signal)).map(value => {
    if (!isRecord(value) || !isId(value.id) || typeof value.name !== 'string') {
      throw new Error('Invalid department response');
    }
    return {id: value.id, name: value.name};
  });
}
