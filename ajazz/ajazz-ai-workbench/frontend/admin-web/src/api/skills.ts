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

export type SkillSubmission = {
  id: string; skill_name: string; description: string; version: string;
  status: 'pending' | 'published' | 'rejected' | 'withdrawn';
  size_bytes: number; sha256: string; submitted_at: string;
  content_passed: boolean | null; security_passed: boolean | null;
  rejection_reason: string | null; release_id: string | null;
};

function submission(value: unknown): SkillSubmission {
  if (!isRecord(value)) throw new Error('Invalid Skill submission');
  const {id, skill_name, description, version, status, size_bytes, sha256, submitted_at,
    content_passed, security_passed, rejection_reason, release_id} = value;
  if (!isId(id) || typeof skill_name !== 'string' || typeof description !== 'string' ||
      typeof version !== 'string' || !versionPattern.test(version) ||
      (status !== 'pending' && status !== 'published' && status !== 'rejected' && status !== 'withdrawn') ||
      typeof size_bytes !== 'number' || !Number.isSafeInteger(size_bytes) || size_bytes <= 0 ||
      typeof sha256 !== 'string' || !/^[a-f0-9]{64}$/i.test(sha256) ||
      typeof submitted_at !== 'string' || !Number.isFinite(Date.parse(submitted_at)) ||
      (content_passed !== null && typeof content_passed !== 'boolean') ||
      (security_passed !== null && typeof security_passed !== 'boolean') ||
      (rejection_reason !== null && typeof rejection_reason !== 'string') || (release_id !== null && !isId(release_id))) {
    throw new Error('Invalid Skill submission');
  }
  return {id, skill_name, description, version, status, size_bytes, sha256, submitted_at,
    content_passed, security_passed, rejection_reason, release_id};
}

export async function loadSubmissions(signal: AbortSignal) {
  return (await items('skills/submissions', signal)).map(submission);
}

export async function submitSkill(file: File, version: string, csrf: string, signal: AbortSignal) {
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
    method: 'POST', csrf, signal, body: {package_base64: packageBase64, version},
  });
  const result = submission(await response.json());
  if (result.status !== 'pending' || result.version !== version || result.size_bytes !== file.size ||
    result.content_passed !== null || result.security_passed !== null || result.release_id !== null) {
    throw new Error('Invalid pending Skill submission');
  }
}

export type SubmissionDecision =
  | {action: 'content-review' | 'security-review'; passed: boolean}
  | {action: 'reject'; reason: string}
  | {action: 'publish'; department_ids: string[]};

export async function decideSubmission(item: SkillSubmission, decision: SubmissionDecision, csrf: string, signal: AbortSignal) {
  const {action, ...body} = decision;
  const response = await adminRequest(`skills/submissions/${encodeURIComponent(item.id)}/${action}`, {
    method: 'POST', csrf, signal, body, knownErrorCode: signingNotConfigured,
  });
  const updated = submission(await response.json());
  if (updated.id !== item.id || updated.sha256 !== item.sha256 || updated.version !== item.version) {
    throw new Error('Unexpected reviewed submission');
  }
  if (decision.action === 'publish') {
    const releases = await loadSkills(signal);
    const release = releases.find(row => row.id === updated.release_id);
    const ids = decision.department_ids;
    if (updated.status !== 'published' || !release || release.status !== 'published' ||
        release.version !== item.version || release.skill_name !== item.skill_name ||
        release.department_ids.length !== ids.length || !ids.every(id => release.department_ids.includes(id))) {
      throw new Error('Unconfirmed Skill publication');
    }
  } else if (decision.action === 'reject') {
    if (updated.status !== 'rejected' || updated.rejection_reason !== decision.reason) throw new Error('Unconfirmed rejection');
  } else {
    const passed = decision.action === 'content-review' ? updated.content_passed : updated.security_passed;
    if (updated.status !== 'pending' || passed !== decision.passed) throw new Error('Unconfirmed review outcome');
  }
  return updated;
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
