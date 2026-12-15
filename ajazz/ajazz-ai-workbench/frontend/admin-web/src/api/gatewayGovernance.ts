import {adminRequest} from './adminHttp';

export const fields = ['message', 'system', 'tool'] as const;
export const kinds = ['email', 'phone', 'identity', 'bank_card', 'secret', 'ipv4'] as const;
export type Field = typeof fields[number];
export type Kind = typeof kinds[number];
export type Policy = {
  revision: number;
  redaction: {enabled: boolean; fields: Field[]; kinds: Kind[]; replacement: string};
  protection: {requests_per_minute: number | null; timeout_seconds: number | null; connect_retries: number};
  glossary: {name: string; count: number; enabled: boolean} | null;
};
export type Change = {redaction: Policy['redaction']} | {protection: Policy['protection']} |
  {action: 'enable' | 'disable' | 'remove'} |
  {action: 'replace'; name: string; format: 'txt' | 'csv'; content: string; enabled: boolean};
export type TestResult = {revision: number; disposition: 'passed' | 'masked' | 'blocked'; hit_count: number; preview?: string};
export type GovernanceEvent = {
  action: 'redaction' | 'protection' | 'glossary_replace' | 'glossary_enable' | 'glossary_disable' | 'glossary_remove' | 'test';
  actor: string; revision: number; outcome: 'saved' | TestResult['disposition']; occurred_at: string; hit_count?: number;
};

const count = (n: number, min = 0, max = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(n) && n >= min && n <= max;
function selection<T>(values: T[], permitted: readonly T[]) {
  return Array.isArray(values) && values.every(value => permitted.includes(value)) && new Set(values).size === values.length;
}
async function policyResponse(response: Response) {
  const data: Policy = await response.json();
  const {redaction: r, protection: p, glossary: g} = data;
  if (!count(data.revision) || typeof r?.enabled !== 'boolean' || !selection(r.fields, fields) || !selection(r.kinds, kinds) ||
      typeof r.replacement !== 'string' || !r.replacement.trim() || !count(p?.connect_retries, 0, 2) ||
      (p.requests_per_minute !== null && !count(p.requests_per_minute, 1, 600)) ||
      (p.timeout_seconds !== null && !count(p.timeout_seconds, 1, 120)) ||
      (g !== null && (typeof g?.name !== 'string' || !count(g.count, 1, 500) || typeof g.enabled !== 'boolean'))) {
    throw new Error('Invalid governance policy');
  }
  return data;
}
export async function getPolicy(signal: AbortSignal) {
  return policyResponse(await adminRequest('gateway/policy', {signal}));
}
export async function savePolicy(expected_revision: number, change: Change, csrf: string, signal: AbortSignal) {
  const path = 'action' in change ? 'gateway/glossary' : 'gateway/policy';
  const saved = await policyResponse(await adminRequest(path, {
    method:'PUT', body:{expected_revision, ...change}, csrf, signal,
  }));
  if (saved.revision <= expected_revision) throw new Error('Invalid governance receipt');
  return saved;
}
export async function testPolicy(expected_revision: number, field: Field, text: string, csrf: string, signal: AbortSignal) {
  const response = await adminRequest('gateway/test', {method:'POST', body:{expected_revision, field, text}, csrf, signal});
  const result: TestResult = await response.json();
  if (result.revision !== expected_revision || !['passed','masked','blocked'].includes(result.disposition) ||
      !count(result.hit_count) || (result.preview != null && typeof result.preview !== 'string')) {
    throw new Error('Invalid governance test');
  }
  return result;
}
export const eventPageSize = 50;
export async function getEvents(offset: number, signal: AbortSignal) {
  const response = await adminRequest(`gateway/governance-events?limit=${eventPageSize}&offset=${offset}`, {signal});
  const {items}: {items: GovernanceEvent[]} = await response.json();
  if (!Array.isArray(items) || !items.every(event => typeof event.actor === 'string' && count(event.revision) &&
      typeof event.occurred_at === 'string' && Number.isFinite(Date.parse(event.occurred_at)) &&
      ['redaction','protection','glossary_replace','glossary_enable','glossary_disable','glossary_remove','test'].includes(event.action) &&
      ['saved','passed','masked','blocked'].includes(event.outcome) && (event.hit_count == null || count(event.hit_count)))) {
    throw new Error('Invalid governance events');
  }
  return items;
}
