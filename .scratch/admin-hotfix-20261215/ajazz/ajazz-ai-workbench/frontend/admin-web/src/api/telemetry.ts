import {adminRequest} from './adminHttp';

export type Period = 'today' | '7d' | '30d' | 'all';
export type Reading = {
  state: 'available' | 'partial' | 'unavailable';
  scope: 'dedicated' | 'unverified';
  read_at: string | null;
};
export type SeriesValues = {calls: number | null; input_tokens: number | null; output_tokens: number | null};
type CostValues = {cost_usd: number | null; unpriced_calls: number | null};
export type SeriesRow = SeriesValues & Partial<CostValues> & {time: string};
export type ModelAggregate = SeriesValues & CostValues & {id: string};
export type Overview = Reading & {
  period: Period;
  bucket: 'hour' | 'day' | 'week' | null;
  since: string | null;
  metrics: SeriesValues & {errors: number | null};
  series: SeriesRow[];
  models?: ModelAggregate[];
  display_cny?: {rate: number | null; stale: boolean} | null;
  pricing?: (CostValues & {currency: 'USD'}) | null;
  quality?: {success_percent?: number | null; mean_ttft_ms?: number | null; timed_calls?: number | null} | null;
};
export type Gateway = Reading & {channels: {id: string; models: string[]}[]};

const record = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null;
const timestamp = (value: unknown): value is string => typeof value === 'string' && Number.isFinite(Date.parse(value));
const count = (value: unknown) => value === null || (Number.isSafeInteger(value) && Number(value) >= 0);
const cost = (value: unknown) => value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0);
function displayCny(value: unknown) {
  return value == null || (record(value) && typeof value.stale === 'boolean' && (value.rate === null ||
    (typeof value.rate === 'number' && value.rate > 0 && value.rate < 2 ** 53)));
}
function pricing(value: unknown) {
  return value == null || (record(value) && value.currency === 'USD' && cost(value.cost_usd) && count(value.unpriced_calls));
}
function seriesRow(value: unknown) {
  return record(value) && timestamp(value.time) &&
    (value.cost_usd === undefined || cost(value.cost_usd)) &&
    (value.unpriced_calls === undefined || count(value.unpriced_calls)) && values(value);
}
function values(value: unknown): value is SeriesValues {
  return record(value) && count(value.calls) && count(value.input_tokens) && count(value.output_tokens);
}
function modelAggregate(value: unknown) {
  return record(value) && typeof value.id === 'string' && value.id.trim() !== '' &&
    cost(value.cost_usd) && count(value.unpriced_calls) && values(value);
}
function reading(value: unknown): value is Reading & Record<string, unknown> {
  return record(value) && (value.state === 'available' || value.state === 'partial' || value.state === 'unavailable') &&
    (value.scope === 'dedicated' || value.scope === 'unverified') && (value.read_at === null || timestamp(value.read_at));
}
function isOverview(value: unknown, period: Period): value is Overview {
  return reading(value) && value.period === period &&
    (value.bucket === 'hour' || value.bucket === 'day' || value.bucket === 'week' || value.bucket === null) &&
    (value.since === null || timestamp(value.since)) && record(value.metrics) && count(value.metrics.errors) && values(value.metrics) &&
    displayCny(value.display_cny) && pricing(value.pricing) && Array.isArray(value.series) && value.series.every(seriesRow) &&
    (value.models === undefined || (Array.isArray(value.models) && value.models.every(modelAggregate)));
}
function isGateway(value: unknown): value is Gateway {
  return reading(value) && Array.isArray(value.channels) && value.channels.every(channel => record(channel) &&
    typeof channel.id === 'string' && Array.isArray(channel.models) && channel.models.every(model => typeof model === 'string'));
}
export async function getOverview(period: Period, signal: AbortSignal) {
  const data: unknown = await (await adminRequest(`overview?period=${period}`, {signal})).json();
  if (!isOverview(data, period)) throw new Error('Invalid overview');
  return data;
}
export async function getGateway(signal: AbortSignal) {
  const data: unknown = await (await adminRequest('gateway/channels', {signal})).json();
  if (!isGateway(data)) throw new Error('Invalid channel list');
  return data;
}
