import { adminRequest } from './adminHttp';

// GET /api/admin/usage and /api/admin/calls, as serialized by FastAPI.
export type UsageWindow = { from: string; to: string; timezone: 'UTC' };
export type UsageCoverage = {
  source: 'ajazz_usage_projection';
  status: 'complete' | 'partial' | 'unavailable';
  collecting_since: string | null;
  projected_through: string | null;
  has_gaps: boolean;
};
export type UsageResult = {
  total: number;
  page: number;
  page_size: number;
  window: UsageWindow;
  coverage: UsageCoverage;
};
export type UsageGroup = {
  group_id: string;
  group_name: string | null;
  dispatched_calls: number | null;
  successful_calls: number | null;
  abnormal_calls: number | null;
  pending_usage_calls: number | null;
  confirmed_input_tokens: number | null;
  confirmed_output_tokens: number | null;
  confirmed_tokens: number | null;
  cost_usd: string | null;
  unpriced_calls: number | null;
};
export type GroupBy = 'employee' | 'department';
export type UsageSummary = UsageResult & { group_by: GroupBy; items: UsageGroup[] };

export const callStatuses = ['started', 'completed', 'failed', 'stopped', 'interrupted', 'incomplete', 'pending-verification', 'rejected'] as const;
export type CallStatus = typeof callStatuses[number];
export type ErrorCategory = 'admission_rejected' | 'quota_rejected' | 'redaction_rejected' | 'upstream_error'
  | 'timeout' | 'invalid_response' | 'interrupted' | 'internal_error';
export type CallMetadata = {
  call_id: string;
  request_id: string | null;
  queue_wait_ms: number | null;
  employee_id: string;
  employee_name: string | null;
  department_id: string;
  department_name: string | null;
  model_id: string;
  started_at: string;
  dispatched: boolean;
  status: CallStatus;
  duration_ms: number | null;
  error_category: ErrorCategory | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  usage_status: 'unknown' | 'confirmed' | 'pending';
  cost_usd: string | null;
  price_version: string | null;
  input_usd_per_million: string | null;
  output_usd_per_million: string | null;
};
export type UsageCalls = UsageResult & { items: CallMetadata[] };
export type UsageDimension = 'model' | 'department';
export type UsageAnalysisValue = {
  series_id: string;
  dispatched_calls: number | null;
  cost_usd: string | null;
  unpriced_calls: number | null;
};
export type UsageAnalysis = {
  series: { id: string; name: string; dispatched_calls: number }[];
  points: { time: string; values: UsageAnalysisValue[] }[];
};
export type UsageTrend = Pick<UsageResult, 'window' | 'coverage'> & {
  analysis?: UsageAnalysis | null;
  bucket: 'hour' | 'day';
  points: {time: string; input_tokens: number | null; output_tokens: number | null}[];
  totals: Pick<UsageGroup, 'dispatched_calls' | 'successful_calls' | 'confirmed_tokens' | 'pending_usage_calls' | 'cost_usd' | 'unpriced_calls'>;
};

// Keep the server's decimal digits, including amounts below a cent.
export function formatUsageCost(value: string | null | undefined, fallback = '暂无数据'): string {
  if (value == null) return fallback;
  const [whole, fraction] = value.split('.');
  const trimmed = fraction?.replace(/0+$/, '');
  return `USD ${trimmed ? `${whole}.${trimmed}` : whole}`;
}

export const getUsageTrend = (query: URLSearchParams, signal: AbortSignal): Promise<UsageTrend> =>
  adminRequest(`usage/trend?${query}`, { signal }).then(response => response.json());

export const getUsage = (query: URLSearchParams, signal: AbortSignal): Promise<UsageSummary> =>
  adminRequest(`usage?${query}`, { signal }).then(response => response.json());
export const getCalls = (query: URLSearchParams, signal: AbortSignal): Promise<UsageCalls> =>
  adminRequest(`calls?${query}`, { signal }).then(response => response.json());


type Counts = {calls: number | null; tokens: number | null; unpriced: number | null};
type Source = Counts & {cost_usd: string | null};
export type Comparison = {
  model_id: string; window: UsageWindow | null; coverage: UsageCoverage | null;
  ledger: Source | null; magpie: Source | null; difference: Counts | null;
  reason: 'scope_unverified' | 'window_unverified' | 'model_unverified' | 'upstream_unavailable' | null;
};
export const getComparison = (model: string, signal: AbortSignal): Promise<Comparison> =>
  adminRequest(`usage/reconciliation?${new URLSearchParams({model_id: model})}`, {signal}).then(response => response.json());
