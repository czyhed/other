import { useMemo, useState } from 'react';
import { formatUsageCost, getUsage, getUsageTrend, type GroupBy, type UsageDimension, type UsageSummary } from '../api/usage';
import { DataState, LoadingHint } from '../components/DataState';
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
