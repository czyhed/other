import { createContext, useCallback, useContext, useLayoutEffect, useState, type RefObject } from 'react';
import { getOverview, type Overview } from '../api/telemetry';
import { getCalls, getUsage, getUsageTrend } from '../api/usage';
import { DataState } from '../components/DataState';
import { TrendChart } from '../features/OverviewTrend';
import { costValue, unpricedCallsLabel, useTelemetryReading } from '../features/TelemetryReading';
import { metric, useUsageReport } from '../features/UsageReport';
import { callsParams, presetWindow, trendParams, usageFilter, usageHref, usageParams, type UsageFilter } from '../features/usageFilters';
import { Metrics, PeriodControl } from '../features/WorkspaceFilters';
import { routeHref } from '../shell/navigation';
import type { FeaturePageProps } from '../shell/page';

const percentage = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const percentLabel = (value: number | null | undefined) => value != null && Number.isFinite(value) && value >= 0 && value <= 100
  ? `${percentage.format(value)}%` : '暂无数据';

export type OverviewSnapshot = {hash: string; filter: UsageFilter; gateway?: Overview};
export const OverviewSnapshotContext = createContext<RefObject<OverviewSnapshot | null> | null>(null);

function overviewHref(window: Pick<UsageFilter, 'period' | 'from' | 'to'>) {
  const params = new URLSearchParams({period: window.period ?? '7d'});
  if (window.period === 'custom' && window.from && window.to) {
    params.set('from', window.from);
    params.set('to', window.to);
  }
  return `${routeHref('operations')}?${params}`;
}

export function OperationsPage(props: FeaturePageProps) {
  const snapshot = useContext(OverviewSnapshotContext);
  const [revision, setRevision] = useState(0);
  const filter = usageFilter(location.hash);
  const period = filter.period ?? '7d';
  const refresh = () => {
    if (snapshot) snapshot.current = null;
    setRevision(value => value + 1);
  };
  return <div className="workspace-report">
    <section className="workspace-panel workspace-filters" aria-label="平台概览筛选">
      <PeriodControl period={period} from={filter.from} to={filter.to} onSelect={window => {
        const href = overviewHref(window);
        if (location.hash === href) refresh();
        else {
          if (snapshot) snapshot.current = null;
          location.hash = href;
        }
      }} />
    </section>
    {period === 'custom' ? <Inspection {...props} filter={filter} /> :
      <GatewayInspection key={revision} {...props} period={period} refresh={refresh} />}
  </div>;
}

function GatewayInspection({period, refresh, ...props}: FeaturePageProps & {
  period: 'today' | '7d' | '30d'; refresh: () => void;
}) {
  const snapshot = useContext(OverviewSnapshotContext);
  const hash = location.hash;
  // Magpie serves moving presets. Reuse the displayed reading when returning to its range.
  const [saved] = useState(() => snapshot?.current?.hash === hash ? snapshot.current : null);
  const [fallback] = useState(() => presetWindow(period));
  const read = useCallback(async (signal: AbortSignal) => saved ? saved.gateway : getOverview(period, signal), [period, saved]);
  const {result} = useTelemetryReading(read, props);
  const data = result.kind === 'ready' && result.data?.scope === 'dedicated' && result.data.state !== 'unavailable'
    ? result.data : undefined;
  const filter: UsageFilter = saved?.filter ?? {page: 1, pageSize: 20, ...fallback};
  if (!saved && data?.since && data.read_at && Date.parse(data.since) < Date.parse(data.read_at)) {
    filter.from = data.since;
    filter.to = data.read_at;
  }
  useLayoutEffect(() => {
    if (snapshot && !saved && !props.signal.aborted && result.kind !== 'loading') {
      snapshot.current = {hash, filter, gateway: data};
    }
  }, [snapshot, saved, props.signal, result.kind, hash, filter, data]);
  if (result.kind === 'loading') return <DataState kind="loading" message="正在读取运行指标。" />;
  return <>
    {!data && <div className="workspace-panel workspace-panel-body">
      <DataState kind="unavailable" title="Magpie 指标暂不可用" message="无法读取运行指标。下方仍可查看 AJAZZ 调用账本。" retry={refresh} />
    </div>}
    <Inspection {...props} filter={filter} gateway={data} />
  </>;
}

function Inspection({filter, gateway, ...props}: FeaturePageProps & {filter: UsageFilter; gateway?: Overview}) {
  const dept = useUsageReport(props, usageParams({...filter, pageSize: 3}, 'department', true).toString(), getUsage).state;
  const failures = useUsageReport(props, callsParams({...filter, pageSize: 1}, {status: 'failed'}).toString(), getCalls).state;
  const departmentResult = dept.kind === 'ready' ? dept.result : undefined;
  const failedResult = failures.kind === 'ready' ? failures.result : undefined;
  const departments = departmentResult?.items.filter(row => row.confirmed_tokens != null) ?? [];
  const coverage = departmentResult?.coverage.status;
  const active = departmentResult && (departmentResult.total > 0 || coverage === 'complete') ? departmentResult.total : null;
  const failed = failedResult && (failedResult.total > 0 || failedResult.coverage.status === 'complete') ? failedResult.total : null;
  return <>
    <InspectionMetrics {...props} filter={filter} gateway={gateway} active={active} />
    <div className="workspace-overview-bottom">
      <section className="workspace-panel" aria-label="部门消耗 Top 3">
        <header className="workspace-panel-head"><h2>部门消耗 Top 3</h2><small>按已确认 Token</small></header>
        <div className="workspace-panel-body workspace-signals">
          {departments.length ? departments.map(row => <a className="workspace-signal" key={row.group_id}
            href={usageHref('usage', {...filter, departmentId: row.group_id})}>
            <strong>{row.group_name ?? row.group_id} <span aria-hidden="true">↗</span></strong>
            <span>{metric(row.confirmed_tokens)}</span>
          </a>) : <p>{dept.kind === 'loading' ? '正在读取部门排行…' :
            dept.kind === 'error' ? '部门排行暂不可用' : '当前范围暂无可排名的部门用量'}</p>}
          {coverage && coverage !== 'complete' && <small>仅按已采集记录排行，窗口覆盖不完整。</small>}
        </div>
      </section>
      <section className="workspace-panel" aria-label="需要关注">
        <header className="workspace-panel-head"><h2>需要关注</h2><small>AJAZZ 调用账本</small></header>
        <div className="workspace-panel-body workspace-signals">
          <a className="workspace-signal workspace-warning" href={usageHref('calls', filter, {calls: {status: 'failed'}})}>
            <span><strong>{failed == null ? '失败请求数暂不可确认' : `${metric(failed)} 次失败请求`}</strong>
              <small>{failedResult?.coverage.status === 'complete' ? '当前周期' : '仅覆盖已采集记录'}</small></span>
            <span>查日志 <span aria-hidden="true">↗</span></span>
          </a>
          {(gateway?.pricing?.unpriced_calls ?? 0) > 0 && <p>{unpricedCallsLabel(gateway?.pricing?.unpriced_calls)}，费用仅包含已计价部分。</p>}
          {!gateway && filter.period === 'custom' && <p>Magpie 不提供自选日期的费用统计。</p>}
        </div>
      </section>
    </div>
  </>;
}

function InspectionMetrics({filter, gateway, active, ...props}: FeaturePageProps & {
  filter: UsageFilter; gateway?: Overview; active: number | null;
}) {
  if (!gateway) return <LedgerMetrics {...props} filter={filter} active={active} />;
  const {bucket, series, pricing} = gateway;
  return <>
    <Metrics items={[
      {label: '总请求数', value: metric(gateway.metrics.calls), note: 'Magpie 网关'},
      {label: '总消耗', value: costValue(pricing?.cost_usd), note: 'Magpie 已计价估算 · USD'},
      {label: '请求成功率', value: percentLabel(gateway.quality?.success_percent), note: 'Magpie 网关'},
      {label: '活跃部门', value: metric(active), note: 'AJAZZ 已派发调用'},
    ]} />
    <section className="workspace-panel" aria-label="全平台消耗趋势">
      <header className="workspace-panel-head"><h2>全平台消耗趋势</h2><small>估算费用（USD）</small></header>
      {bucket ? <TrendChart rows={series.map(point => ({time: point.time, value: point.cost_usd ?? null}))}
        bucket={bucket} cutoff={gateway.read_at} chart="area" unit="usd" source="Magpie 源时区 · 已计价估算" /> :
        <div className="workspace-panel-body"><DataState kind="empty" title="暂无分时数据" /></div>}
    </section>
  </>;
}

function LedgerMetrics({filter, active, ...props}: FeaturePageProps & {filter: UsageFilter; active: number | null}) {
  const {state} = useUsageReport(props, trendParams(filter).toString(), getUsageTrend);
  const result = state.kind === 'ready' ? state.result : undefined;
  const totals = result?.totals;
  const count = totals?.dispatched_calls ?? null;
  const successful = totals?.successful_calls;
  return <>
    <Metrics items={[
      {label: '总请求数', value: metric(count), note: 'AJAZZ 已采集派发'},
      {label: '总消耗', value: metric(totals?.confirmed_tokens ?? null), note: '已确认 Token · 无区间费用'},
      {label: '请求成功率', value: percentLabel(count && successful != null ? 100 * successful / count : null), note: '已采集派发口径'},
      {label: '活跃部门', value: metric(active), note: 'AJAZZ 已派发调用'},
    ]} />
    <section className="workspace-panel" aria-label="全平台消耗趋势">
      <header className="workspace-panel-head"><h2>全平台消耗趋势</h2><small>已确认 Token</small></header>
      {result ? <TrendChart rows={result.points.map(point => ({time: point.time,
        value: point.input_tokens != null && point.output_tokens != null ? point.input_tokens + point.output_tokens : null}))}
        bucket={result.bucket} chart="area" unit="tokens" source="AJAZZ 调用账本 · UTC" /> :
        <div className="workspace-panel-body"><DataState kind={state.kind === 'loading' ? 'loading' : 'unavailable'} /></div>}
    </section>
  </>;
}
