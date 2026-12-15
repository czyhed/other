import { useCallback, useMemo, useState } from 'react';
import { formatUsageCost, getComparison, getUsage, getUsageTrend, type GroupBy, type UsageDimension, type UsageSummary } from '../api/usage';
import { DataState, LoadingHint } from '../components/DataState';
import { useTelemetryReading, utcTime } from '../features/TelemetryReading';
import { UsageCharts } from '../features/UsageCharts';
import { metric, pricingCoverage, ReportEmpty, ReportPages, ReportProblem, ReportResults, useUsageReport } from '../features/UsageReport';
import { parentUsageHref, trendParams, usageFilter, usageHref, usageParams, usageRouteParams, type UsageFilter } from '../features/usageFilters';
import { Metrics, useWorkspaceLookups, WorkspaceFilters } from '../features/WorkspaceFilters';
import type { FeaturePageProps } from '../shell/page';

const percent = new Intl.NumberFormat('zh-CN', {style: 'percent', maximumFractionDigits: 1});

export function UsagePage(props: FeaturePageProps) {
  const {hash, employeeId} = props;
  // The history entry gets its server-selected end once the request succeeds.
  const filter = useMemo(() => usageFilter(hash, employeeId), [hash, employeeId]);
  const route = usageRouteParams(hash);
  const groupBy = route.get('groupBy') === 'department' ? 'department' : 'employee';
  const returnTo = parentUsageHref(route);
  const {state, retry} = useUsageReport(props, usageParams(filter, groupBy, true).toString(), getUsage);
  const selected = state.kind === 'ready' ? {...filter, to: state.result.window.to} : filter;
  const href = (next: UsageFilter) => usageHref('usage', next, {groupBy, returnTo});
  return <div className="workspace-report usage-report">
    <WorkspaceFilters filter={selected} onChange={next => { location.hash = href(next); }} />
    {returnTo && <div><a className="workspace-button" href={returnTo}>返回上一级用量</a></div>}
    <ReportResults pending={state.kind === 'loading'}>
      {state.kind === 'ready' ? <UsageDetails {...props} filter={selected} primary={state.result} returnTo={returnTo} /> :
        state.kind === 'loading' ? <LoadingHint /> : <ReportProblem state={state} retry={retry} recentHref={href({...selected, period: undefined, from: undefined, to: undefined, page: 1})} />}
    </ReportResults>
  </div>;
}

function UsageDetails({primary, filter, returnTo, ...props}: FeaturePageProps & {
  primary: UsageSummary; filter: UsageFilter; returnTo?: string;
}) {
  const [dimension, setDimension] = useState<UsageDimension>('department');
  // Pin the end across panels. An omitted start keeps the server's rolling retention boundary.
  const exact = {...filter, to: primary.window.to};
  const otherGroup = primary.group_by === 'employee' ? 'department' : 'employee';
  const other = useUsageReport(props, usageParams({...exact, page: 1}, otherGroup, true).toString(), getUsage).state;
  const trendQuery = trendParams(exact);
  trendQuery.set('dimension', dimension);
  const {state: trend, previousResult} = useUsageReport(props, trendQuery.toString(), getUsageTrend);
  const timeSeries = trend.kind === 'ready' ? trend.result : undefined;
  // The dimension changes the grouping only. These totals cover the same filters and window.
  const totals = (timeSeries ?? previousResult)?.totals;
  const tokens = totals?.confirmed_tokens ?? null;
  const current = usageHref('usage', filter, {groupBy: primary.group_by, returnTo});
  const table = (groupBy: GroupBy) => {
    const result = primary.group_by === groupBy ? primary : other.kind === 'ready' ? other.result : undefined;
    const heading = groupBy === 'department' ? '部门消耗排行' : '个人消耗明细';
    return <section className="workspace-panel" aria-label={heading} aria-busy={!result && other.kind === 'loading'}>
      <header className="workspace-panel-head"><h2>{heading}</h2><small>按已确认 Token</small></header>
      <div className="workspace-panel-body">
        {result ? <UsageTable result={result} filter={filter} current={current} returnTo={returnTo} tokens={tokens} /> :
          other.kind === 'loading' ? <LoadingHint /> : <DataState kind={other.kind === 'forbidden' ? 'forbidden' : 'unavailable'} />}
      </div>
    </section>;
  };
  return <>
    <Metrics items={[
      {label: '已派发请求', value: metric(totals?.dispatched_calls ?? null)},
      {label: '已确认 Token', value: metric(tokens), note: '调用回执'},
      {label: '用量待确认', value: metric(totals?.pending_usage_calls ?? null), note: '请求数'},
      {label: '内部估算费用', value: formatUsageCost(totals?.cost_usd),
        note: pricingCoverage(totals?.unpriced_calls)},
    ]} />
    <UsageCharts dimension={dimension} setDimension={setDimension} state={trend} totals={totals} />
    {table(primary.group_by)}
    {table(otherGroup)}
    <section className="workspace-panel" aria-label="独立对账">
      <header className="workspace-panel-head"><h2>Magpie 独立对账</h2></header>
      <div className="workspace-panel-body">
        <p>员工用量和内部费用仅取自工作台账本。对账单独使用网关近 7 天的已核验窗口，不改变上方统计。</p>
        {filter.modelId && !filter.departmentId && !filter.employeeId ?
          <ComparisonAction key={filter.modelId} model={filter.modelId} {...props} /> :
          <p>请选择一个模型并清除员工、部门筛选；网关不提供个人或部门汇总。</p>}
      </div>
    </section>
  </>;
}

function UsageTable({result, filter, current, returnTo, tokens}: {
  result: UsageSummary; filter: UsageFilter; current: string; returnTo?: string; tokens: number | null;
}) {
  const {employees} = useWorkspaceLookups();
  const department = result.group_by === 'department';
  const first = {...filter, page: 1};
  const departmentByEmployee = new Map(employees.map(employee => [employee.id, employee.department]));
  return <>
    {result.items.length === 0 ? <ReportEmpty result={result} message="查询窗口内没有匹配的用量分组" /> :
      <div className="admin-table-scroll" role="region" aria-label={department ? '部门消耗排行表格' : '个人消耗明细表格'} tabIndex={0}>
        <table className="usage-table workspace-table"><thead><tr>
          <th scope="col">{department ? '部门' : '员工'}</th>
          {!department && <th scope="col">名册当前部门</th>}
          <th scope="col" aria-sort="descending">已确认 Token</th><th scope="col">已派发请求</th>
          <th scope="col">成功请求</th><th scope="col">异常请求</th>
          <th scope="col">已确认输入 Token</th><th scope="col">已确认输出 Token</th>
          <th scope="col">用量待确认</th><th scope="col">已确认 Token 占比</th>
          <th scope="col">内部估算费用</th><th scope="col">未计价请求</th><th scope="col">操作</th>
        </tr></thead><tbody>{result.items.map(row => {
          const scoped = department ? {...first, departmentId: row.group_id} : {...first, employeeId: row.group_id};
          return <tr key={row.group_id} data-group-id={row.group_id}>
            <th scope="row"><a className="workspace-table-link" href={usageHref('usage', scoped, {
              returnTo: department ? current : returnTo,
            })}>{row.group_name ?? row.group_id}</a></th>
            {!department && <td>{departmentByEmployee.get(row.group_id) ?? '未知'}</td>}
            <td>{metric(row.confirmed_tokens)}</td><td>{metric(row.dispatched_calls)}</td>
            <td>{metric(row.successful_calls)}</td><td>{metric(row.abnormal_calls)}</td>
            <td>{metric(row.confirmed_input_tokens)}</td><td>{metric(row.confirmed_output_tokens)}</td>
            <td>{metric(row.pending_usage_calls)}</td>
            <td>{tokens && row.confirmed_tokens != null ? percent.format(row.confirmed_tokens / tokens) : '—'}</td>
            <td>{formatUsageCost(row.cost_usd, '—')}</td><td>{metric(row.unpriced_calls)}</td>
            <td><a className="workspace-table-link" href={usageHref('calls', scoped, {returnTo: current})}>查看调用日志</a></td>
          </tr>;
        })}</tbody></table>
      </div>}
    <ReportPages result={result} href={page => usageHref('usage', {...filter, page}, {groupBy: result.group_by, returnTo})} />
  </>;
}


function ComparisonAction({model, ...props}: FeaturePageProps & {model: string}) {
  const [open, setOpen] = useState(false);
  return open ? <ComparisonReading model={model} {...props} /> :
    <button className="workspace-button" onClick={() => setOpen(true)}>核对网关汇总</button>;
}

function ComparisonReading({model, ...props}: FeaturePageProps & {model: string}) {
  const read = useCallback((signal: AbortSignal) => getComparison(model, signal), [model]);
  const {result, refresh} = useTelemetryReading(read, props);
  if (result.kind === 'loading') return <LoadingHint />;
  if (result.kind !== 'ready') return <DataState kind={result.kind === 'forbidden' ? 'forbidden' : 'unavailable'} retry={refresh} />;
  const {reason, window, ledger, magpie, difference, coverage} = result.data;
  if (reason || !window || !ledger || !magpie || !difference) {
    const reasons = {scope_unverified: '无法核验专属企业范围', window_unverified: '无法核验网关截止时间或模型汇总范围',
      model_unverified: '没有该模型的已核验汇总', upstream_unavailable: '网关汇总不可用'};
    return <DataState kind="unavailable" title="暂不能对账" message={reason ? reasons[reason] : '对账数据不完整'} retry={refresh} />;
  }
  return <>
    <p>{model} · {utcTime(window.from)} 至 {utcTime(window.to)}（不含截止时刻）</p>
    <div className="admin-table-scroll"><table className="usage-table workspace-table"><thead><tr>
      <th scope="col">来源</th><th scope="col">请求数</th><th scope="col">Token</th><th scope="col">未计价数</th><th scope="col">已计价小计</th>
    </tr></thead><tbody>{([
      ['工作台账本', ledger, formatUsageCost(ledger.cost_usd, '未知')],
      ['Magpie 汇总', magpie, formatUsageCost(magpie.cost_usd, '未知')],
      ['网关减账本', difference, '不相加'],
    ] as const).map(([label, counts, cost]) => <tr key={label}><th scope="row">{label}</th>
      <td>{metric(counts.calls)}</td><td>{metric(counts.tokens)}</td><td>{metric(counts.unpriced)}</td><td>{cost}</td></tr>)}</tbody></table></div>
    <p>账本统计已派发调用和已确认 Token；网关未计价数按尝试计，可能含重试。{coverage?.status !== 'complete' && '账本采集覆盖不完整，差值仅对比已观测记录。'}</p>
    <button className="workspace-button" onClick={refresh}>重新核对</button>
  </>;
}
