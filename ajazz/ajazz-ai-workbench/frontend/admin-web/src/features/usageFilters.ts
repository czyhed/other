import type { GroupBy } from '../api/usage';
import { routeHref } from '../shell/navigation';

export type ReportPeriod = 'today' | '7d' | '30d' | 'custom';

export type UsageFilter = {
  period?: ReportPeriod;
  from?: string;
  to?: string;
  employeeId?: string;
  departmentId?: string;
  modelId?: string;
  page: number;
  pageSize: number;
};

function pageNumber(value: string | null, fallback: number, max: number) {
  const number = Number(value);
  return Number.isInteger(number) && number >= 1 && number <= max ? number : fallback;
}

export function usageFilter(hash: string, employeeId?: string): UsageFilter {
  const params = usageRouteParams(hash);
  const field = (name: string) => params.get(name)?.trim() || undefined;
  const period = field('period');
  return {
    period: period === 'today' || period === '7d' || period === '30d' || period === 'custom' ? period : undefined,
    from: field('from'), to: field('to') ?? rememberedWindowEnd(hash), employeeId,
    departmentId: field('departmentId'), modelId: field('modelId'),
    page: pageNumber(params.get('page'), 1, 1_000_000), pageSize: pageNumber(params.get('pageSize'), 20, 100),
  };
}

export const usageRouteParams = (hash: string) => new URLSearchParams(hash.split(/\?(.*)/s, 2)[1]);

// The initial URL may be a bare shell/roster link. Give that history entry a
// stable server-selected end without remounting the shell or changing its hash.
const rememberedWindowEnd = (hash: string): string | undefined =>
  history.state?.usageWindow?.hash === hash ? history.state.usageWindow.to : undefined;

export function rememberWindowEnd(hash: string, to: string) {
  if (!usageRouteParams(hash).has('to') && !rememberedWindowEnd(hash)) {
    history.replaceState({ ...history.state, usageWindow: { hash, to } }, '');
  }
}

export function forgetWindowEnd() {
  history.replaceState({ ...history.state, usageWindow: null }, '');
}

export function parentUsageHref(params: URLSearchParams) {
  const parent = params.get('returnTo');
  const usage = routeHref('usage');
  return parent === usage || parent?.startsWith(`${usage}?`) ? parent : undefined;
}

export type CallFilter = { status?: string; callId?: string };
export const callFilter = (params: URLSearchParams): CallFilter => ({
  status: params.get('status')?.trim() || undefined,
  callId: params.get('callId')?.trim() || undefined,
});

export function usageHref(route: 'usage' | 'calls', filter: UsageFilter, options: {
  groupBy?: GroupBy;
  returnTo?: string;
  calls?: CallFilter;
} = {}) {
  const [path, query] = routeHref(route, { employeeId: filter.employeeId }).split('?');
  const params = new URLSearchParams(query);
  if (filter.period) params.set('period', filter.period);
  if (filter.from) params.set('from', filter.from);
  if (filter.to) params.set('to', filter.to);
  if (filter.departmentId) params.set('departmentId', filter.departmentId);
  if (filter.modelId) params.set('modelId', filter.modelId);
  if (filter.page !== 1) params.set('page', String(filter.page));
  if (filter.pageSize !== 20) params.set('pageSize', String(filter.pageSize));
  if (route === 'usage' && options.groupBy === 'department') params.set('groupBy', options.groupBy);
  if (route === 'calls') {
    if (options.calls?.status) params.set('status', options.calls.status);
    if (options.calls?.callId) params.set('callId', options.calls.callId);
  }
  if (options.returnTo) params.set('returnTo', options.returnTo);
  return params.size ? `${path}?${params}` : path;
}

function baseParams(filter: UsageFilter) {
  const params = new URLSearchParams({ page: String(filter.page), page_size: String(filter.pageSize) });
  if (filter.from) params.set('from', filter.from);
  if (filter.to) params.set('to', filter.to);
  if (filter.employeeId) params.set('employee_id', filter.employeeId);
  if (filter.departmentId) params.set('department_id', filter.departmentId);
  if (filter.modelId) params.set('model_id', filter.modelId);
  return params;
}

export function usageParams(filter: UsageFilter, groupBy: GroupBy, ranked = false) {
  const params = baseParams(filter);
  params.set('group_by', groupBy);
  if (ranked) params.set('sort', 'confirmed_tokens');
  return params;
}

export function trendParams(filter: UsageFilter) {
  const params = baseParams(filter);
  params.delete('page');
  params.delete('page_size');
  const duration = Date.parse(filter.to ?? '') - Date.parse(filter.from ?? '');
  params.set('bucket', filter.period === 'today' && duration > 0 && duration <= DAY ? 'hour' : 'day');
  return params;
}

const DAY = 86_400_000;

export function presetWindow(period: Exclude<ReportPeriod, 'custom'>, now = new Date()) {
  const midnight = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const daysBack = period === 'today' ? 0 : period === '7d' ? 6 : 29;
  return {period, from: new Date(midnight - daysBack * DAY).toISOString(), to: now.toISOString()};
}

export function customWindow(start: string, end: string, now = new Date()) {
  const from = Date.parse(`${start}T00:00:00Z`);
  const through = Date.parse(`${end}T00:00:00Z`);
  const to = Math.min(through + DAY, now.getTime());
  if (!Number.isFinite(from) || !Number.isFinite(through) || from > through || from >= to || from < now.getTime() - 30 * DAY) {
    return undefined;
  }
  return {period: 'custom' as const, from: new Date(from).toISOString(), to: new Date(to).toISOString()};
}

export function callsParams(filter: UsageFilter, calls: CallFilter) {
  const params = baseParams(filter);
  if (calls.status) params.set('status', calls.status);
  if (calls.callId) params.set('call_id', calls.callId);
  return params;
}
