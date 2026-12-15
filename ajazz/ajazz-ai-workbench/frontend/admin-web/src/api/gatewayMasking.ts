import {AdminError, adminRequest} from './adminHttp';

type Share = {name: string; n: number};
type Seen = {kind: string; by: string; n: number; requests: number; last: string};
type Checked = {name: string; looked: number; masked: number; whole: number};
export type MaskingSummary = {
  days: {day: string; n: number; requests: number; distinct: number}[];
  n: number;
  requests: number;
  distinct: number;
  agents: Share[];
  providers: Share[];
  kinds: Share[];
  by: Record<string, number>;
  checked: Checked[];
  values: Seen[];
  restored: number | null;
};
type MaskingValue = {kind: string; by: string; n: number; back: number | null; placeholder: string; warned: boolean};
export type MaskingRecord = {
  key: string;
  t: string;
  agent: string;
  provider: string;
  model: string;
  n: number;
  blocked: boolean;
  took: number | null;
  values: MaskingValue[];
};
export const maskingFilters = ['agent', 'provider', 'by', 'kind'] as const;
export type MaskingFilter = typeof maskingFilters[number];
export type MaskingFilters = Partial<Record<MaskingFilter, string>>;

const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const optionalCount = (n: number | null) => n === null || count(n);
const label = (value: string) => typeof value === 'string' && /^[\p{L}\p{N}_ .:/+\-]{0,128}$/u.test(value);
const stamp = (value: string) => typeof value === 'string' && /^\d{4}-\d\d-\d\dT[0-9:.+Z-]{8,32}$/.test(value) && Number.isFinite(Date.parse(value));
const key = (value: string) => typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value);
const shares = (values: Share[]) => Array.isArray(values) && values.every(value => label(value.name) && count(value.n));
const word = (value: Seen | MaskingValue) => label(value.kind) && label(value.by) && count(value.n);

export async function getMaskingSummary(days: '7' | '30', signal: AbortSignal) {
  const response = await adminRequest(`gateway/masking/summary?days=${days}`, {signal});
  const data: MaskingSummary = await response.json();
  if (!count(data.n) || !count(data.requests) || !count(data.distinct) || !optionalCount(data.restored) ||
      !Array.isArray(data.days) || !data.days.length || data.days.length > Number(days) || !data.days.every(day => typeof day.day === 'string' &&
        /^\d{4}-\d\d-\d\d$/.test(day.day) && count(day.n) && count(day.requests) && count(day.distinct)) ||
      !shares(data.agents) || !shares(data.providers) || !shares(data.kinds) ||
      !data.by || typeof data.by !== 'object' || Array.isArray(data.by) ||
      !Object.entries(data.by).every(([name, n]) => label(name) && count(n)) ||
      !Array.isArray(data.checked) || !data.checked.every(row =>
        label(row.name) && count(row.looked) && count(row.masked) && count(row.whole)) ||
      !Array.isArray(data.values) || !data.values.every(value => word(value) && count(value.requests) && stamp(value.last))) {
    throw new Error('Invalid masking summary');
  }
  return data;
}

function record(data: MaskingRecord): MaskingRecord {
  if (!key(data.key) || !stamp(data.t) || !label(data.agent) || !label(data.provider) || !label(data.model) ||
      !count(data.n) || typeof data.blocked !== 'boolean' ||
      (data.took !== null && (!Number.isFinite(data.took) || data.took < 0)) ||
      !Array.isArray(data.values) || !data.values.every(value => word(value) && optionalCount(value.back) &&
        typeof value.placeholder === 'string' && typeof value.warned === 'boolean')) {
    throw new Error('Invalid masking record');
  }
  const values = data.values.map(({kind, by, n, back, placeholder, warned}) => ({kind, by, n, back, warned,
    placeholder: !warned && /^\{\{[A-Z0-9_]{1,32}_[a-z2-7]{8}\}\}$/.test(placeholder) ? placeholder : '',
  }));
  return {key: data.key, t: data.t, agent: data.agent, provider: data.provider, model: data.model,
    n: data.n, blocked: data.blocked, took: data.took, values};
}

export async function getMaskingRecords(filters: MaskingFilters, before: string | undefined, signal: AbortSignal) {
  const query = new URLSearchParams({limit: '50'});
  if (before) query.set('before', before);
  for (const filter of maskingFilters) {
    const value = filters[filter];
    if (value) query.set(filter, value);
  }
  const response = await adminRequest(`gateway/masking/records?${query}`, {signal});
  const data: {records: MaskingRecord[]; more: boolean} = await response.json();
  if (!Array.isArray(data.records) || typeof data.more !== 'boolean' || data.records.length > 50) {
    throw new Error('Invalid masking records');
  }
  return {records: data.records.map(record), more: data.more};
}

export type MaskingContent = {key: string; body: string | null; values: Record<string, string>};

export async function getMaskingContent(requestKey: string, signal: AbortSignal): Promise<MaskingContent> {
  const response = await adminRequest(`gateway/masking/content?${new URLSearchParams({key: requestKey})}`, {signal});
  const data: MaskingContent = await response.json();
  if (data.key !== requestKey || (data.body !== null && typeof data.body !== 'string') || !data.values ||
      typeof data.values !== 'object' || Array.isArray(data.values) ||
      !Object.values(data.values).every(value => typeof value === 'string')) throw new Error('Invalid request content');
  return data;
}

export async function getMaskingRecord(requestKey: string, signal: AbortSignal) {
  try {
    const response = await adminRequest(`gateway/masking/record?${new URLSearchParams({key: requestKey})}`, {signal});
    const data = record(await response.json());
    if (data.key !== requestKey) throw new Error('Mismatched masking record');
    return data;
  } catch (error) {
    if (error instanceof AdminError && error.status === 404) return null;
    throw error;
  }
}
