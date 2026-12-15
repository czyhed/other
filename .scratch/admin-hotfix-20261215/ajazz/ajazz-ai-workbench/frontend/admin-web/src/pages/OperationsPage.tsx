import { createContext, useCallback, useContext, useLayoutEffect, useState, type RefObject } from 'react';
import { getOverview, type Overview } from '../api/telemetry';
import { getCalls, getUsage, getUsageTrend } from '../api/usage';
import { DataState } from '../components/DataState';
import { ConsumptionTrend, ModelCallAnalysis } from '../features/OverviewTrend';
import { costValue, unpricedCallsLabel, useTelemetryReading, utcTime } from '../features/TelemetryReading';
import { metric, reportTotal, useUsageReport } from '../features/UsageReport';
import { callsParams, presetWindow, trendParams, usageFilter, usageHref, usageParams, type UsageFilter } from '../features/usageFilters';
import { Metrics, PeriodControl } from '../features/WorkspaceFilters';
import { routeHref } from '../shell/navigation';
import type { FeaturePageProps } from '../shell/page';

const percentage = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const percentLabel = (value: number | null | undefined) => value != null && Number.isFinite(value) && value >= 0 && value <= 100
  ? `${percentage.format(value)}%` : '暂无数据';

export type OverviewSnapshot = {hash: string; gateway: Overview};
export const OverviewSnapshotContext = createContext<RefObject<OverviewSnapshot | null> | null>(null);

function overviewHref(window: Pick<UsageFilter, 'period' | 'from' | 'to'>) {
  const params = new URLSearchParams({period: window.period ?? 'today'});
  if (window.period === 'custom' && window.from && window.to) {
    params.set('from', window.from);
    params.set('to', window.to);
  }
  return `${routeHref('operations')}?${params}`;
}

export function OperationsPage(props: FeaturePageProps) {
  const snapshot = useContext(OverviewSnapshotContext);
  const [revision, setRevision] = useState(0);
  const filter = usageFilter(props.hash);
  const period = filter.period ?? 'today';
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
    {period === 'custom' ? <Inspection key={props.hash} {...props} filter={filter} /> :
      <GatewayInspection key={`${props.hash}:${revision}`} {...props} period={period} refresh={refresh} />}
  </div>;
}

function GatewayInspection({period, refresh, ...props}: FeaturePageProps & {
  period: 'today' | '7d' | '30d'; refresh: () => void;
}) {
  const snapshot = useContext(OverviewSnapshotContext);
  const hash = location.hash;
  const [saved, setSaved] = useState(() => snapshot?.current?.hash === hash ? snapshot.current.gateway : undefined);
  const [fallback] = useState(() => presetWindow(period));
  const read = useCallback((signal: AbortSignal) => getOverview(period, signal), [period]);
  const {result} = useTelemetryReading(read, props);
  const latest = result.kind === 'ready' && result.data.scope === 'dedicated' && result.data.state !== 'unavailable'
    ? result.data : undefined;
  // Recheck access on return. Keep drilldowns pinned when the moving preset advances.
  const pinned = saved?.read_at && latest?.read_at && Date.parse(saved.read_at) < Date.parse(latest.read_at);
  const data = pinned ? saved : latest;
  const filter: UsageFilter = {page: 1, pageSize: 20, ...fallback};
  const from = data?.since, to = data?.read_at;
  const hasWindow = from && to && Date.parse(from) < Date.parse(to);
  if (hasWindow) {
    filter.from = from;
    filter.to = to;
  }
  useLayoutEffect(() => {
    if (snapshot && !props.signal.aborted && result.kind !== 'loading') {
      snapshot.current = data && hasWindow ? {hash, gateway: data} : null;
    }
  }, [snapshot, props.signal, result.kind, hash, hasWindow, data]);
  if (result.kind === 'loading') return <DataState kind="loading" message="正在读取运行指标。" />;
  if (result.kind === 'forbidden') return <DataState kind="forbidden" message="当前账号无法读取平台概览。" />;
  return <>
    <div className="workspace-panel workspace-panel-body">
      {data ? <><div className="reading-meta" role="status">
        {!pinned && <button type="button" className="workspace-button" onClick={refresh}>刷新概览</button>}
        {pinned && <><strong>上次快照</strong>
          <button type="button" className="workspace-button" onClick={() => setSaved(undefined)}>查看最新数据</button></>}
        {data.state === 'partial' && <strong>部分可用 · 网关指标覆盖不完整</strong>}
        <span>读取时间　{data.read_at ? <time dateTime={data.read_at}>{utcTime(data.read_at)}</time> : '未知'}</span>
      </div>
        <div className="reading-meta" aria-label="Magpie Token 用量">
          <span>输入 Token　<strong>{metric(data.metrics.input_tokens)}</strong></span>
          <span>输出 Token　<strong>{metric(data.metrics.output_tokens)}</strong></span>
        </div>
      </> : <DataState kind="unavailable" title="Magpie 指标暂不可用" message="无法读取运行指标。下方仍可查看 AJAZZ 调用账本。" retry={refresh} />}
    </div>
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
  const unpriced = gateway?.pricing?.unpriced_calls;
  const active = reportTotal(departmentResult);
  const failed = reportTotal(failedResult);
  const departmentMessage = {
    loading: '正在读取部门排行…',
    forbidden: '无权限访问部门排行',
    error: '部门排行暂不可用',
    ready: coverage === 'unavailable' ? '采集覆盖不可用' : '当前范围暂无可排名的部门用量',
  }[dept.kind];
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
          </a>) : <p>{departmentMessage}</p>}
          {(coverage === 'partial' || (coverage === 'unavailable' && departments.length > 0)) && <small>仅按已采集记录排行，窗口覆盖不完整。</small>}
        </div>
      </section>
      <section className="workspace-panel" aria-label="需要关注">
        <header className="workspace-panel-head"><h2>需要关注</h2><small>AJAZZ 调用账本</small></header>
        <div className="workspace-panel-body workspace-signals">
          {failures.kind === 'forbidden' ? <p>无权限访问调用日志</p> :
          <a className="workspace-signal workspace-warning" href={usageHref('calls', filter, {calls: {status: 'failed'}})}>
            <span><strong>{failed == null ? '失败请求数暂不可确认' : `${metric(failed)} 次失败请求`}</strong>
              <small>{failedResult?.coverage.status === 'complete' ? '当前周期' : '仅覆盖已采集记录'}</small></span>
            <span>查日志 <span aria-hidden="true">↗</span></span>
          </a>}
          {gateway && <p>{unpricedCallsLabel(unpriced)}{unpriced != null && unpriced > 0 && '，费用仅包含已计价部分。'}</p>}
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
  const {bucket, series, pricing, metrics, display_cny} = gateway;
  const rate = display_cny?.rate;
  const unit = rate ? 'cny' : 'usd';
  const amount = (usd?: number | null) => usd == null ? null : usd * (rate ?? 1);
  const costNote = rate ? `Magpie 已计价估算 · CNY${display_cny?.stale ? '（缓存汇率）' : ''}` :
    display_cny ? '汇率不可用 · 暂按 USD 显示' : 'Magpie 已计价估算 · USD';
  const tokens = metrics.input_tokens != null && metrics.output_tokens != null
    ? metrics.input_tokens + metrics.output_tokens : null;
  return <>
    <Metrics items={[
      {label: '总请求数', value: metric(metrics.calls), note: 'Magpie 网关'},
      {label: '总 Token', value: metric(tokens), note: 'Magpie 输入与输出'},
      {label: '总消耗', value: costValue(amount(pricing?.cost_usd), unit), note: costNote},
      {label: '请求成功率', value: percentLabel(gateway.quality?.success_percent), note:
        gateway.quality?.success_percent != null ? 'Magpie 网关' : metrics.calls === 0 ? '本期暂无请求' :
        metrics.calls == null ? '网关请求总数未知' : '错误或取消统计不完整'},
      {label: '活跃部门', value: metric(active), note: 'AJAZZ 已派发调用'},
    ]} />
    <ConsumptionTrend key={unit} unit={unit} data={bucket ? {
      rows: series.map(point => ({time: point.time, value: amount(point.cost_usd)})),
      bucket, cutoff: gateway.read_at, source: 'Magpie 源时区 · 已计价估算',
    } : undefined} />
    <ModelCallAnalysis overview={gateway} />
  </>;
}

function LedgerMetrics({filter, active, ...props}: FeaturePageProps & {filter: UsageFilter; active: number | null}) {
  const {state} = useUsageReport(props, trendParams(filter).toString(), getUsageTrend);
  if (state.kind === 'forbidden') return <DataState kind="forbidden" message="当前账号无法读取用量趋势。" />;
  const result = state.kind === 'ready' ? state.result : undefined;
  const totals = result?.totals;
  const count = totals?.dispatched_calls ?? null;
  const successful = totals?.successful_calls;
  return <>
    <Metrics items={[
      {label: '总请求数', value: metric(count), note: 'AJAZZ 已采集派发'},
      {label: '总 Token', value: metric(totals?.confirmed_tokens ?? null), note: 'AJAZZ 已确认回执'},
      {label: '总消耗', value: '暂无数据', note: '区间费用不可用'},
      {label: '请求成功率', value: percentLabel(count && successful != null ? 100 * successful / count : null), note: '已采集派发口径'},
      {label: '活跃部门', value: metric(active), note: 'AJAZZ 已派发调用'},
    ]} />
    <ConsumptionTrend unit="tokens" pending={state.kind === 'loading'} data={result ? {
      rows: result.points.map(point => ({time: point.time,
        value: point.input_tokens != null && point.output_tokens != null ? point.input_tokens + point.output_tokens : null})),
      bucket: result.bucket, source: 'AJAZZ 调用账本 · UTC',
    } : undefined} />
  </>;
}
