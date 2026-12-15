import { useMemo, useRef, useState, type FormEvent } from 'react';
import { StatusPill } from '@ajazz/ui';
import { callStatuses, formatUsageCost, getCalls, type CallMetadata, type CallStatus, type ErrorCategory } from '../api/usage';
import { metric, ReportEmpty, ReportPages, ReportProblem, ReportResults, reportTotal, useUsageReport } from '../features/UsageReport';
import { callFilter, callsParams, parentUsageHref, usageFilter, usageHref, usageRouteParams, type UsageFilter } from '../features/usageFilters';
import { WorkspaceFilters } from '../features/WorkspaceFilters';
import type { FeaturePageProps } from '../shell/page';

const statusLabels: Record<CallStatus, string> = {
  started: '已开始', completed: '已完成', failed: '失败', stopped: '已停止', interrupted: '已中断',
  incomplete: '未完成', 'pending-verification': '待核验', rejected: '拒绝',
};
const errorLabels: Record<ErrorCategory, string> = {
  admission_rejected: '准入拒绝', quota_rejected: '额度拒绝', redaction_rejected: '脱敏规则拒绝', upstream_error: '上游错误',
  timeout: '超时', invalid_response: '无效响应', interrupted: '中断', internal_error: '内部错误',
};
const statusText = (status: CallStatus) => Object.hasOwn(statusLabels, status) ? statusLabels[status] : '未知';
const duration = (row: CallMetadata) => row.duration_ms == null ? '—' : `${metric(row.duration_ms)} ms`;
const callCost = (row: CallMetadata) => formatUsageCost(row.cost_usd, row.dispatched ? '未计价' : '未派发');
const sortTime = new Intl.DateTimeFormat('zh-CN', {timeZone: 'UTC', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'});
const displayTime = (stamp: string) => Number.isFinite(Date.parse(stamp)) ? sortTime.format(new Date(stamp)) : stamp;

export function CallsPage(props: FeaturePageProps) {
  const {hash, employeeId} = props;
  const filter = useMemo(() => usageFilter(hash, employeeId), [hash, employeeId]);
  const [detail, setDetail] = useState<CallMetadata>();
  const dialog = useRef<HTMLDialogElement>(null);
  const route = usageRouteParams(hash);
  const calls = callFilter(route);
  const returnTo = parentUsageHref(route);
  const {state, retry} = useUsageReport(props, callsParams(filter, calls).toString(), getCalls);
  const selected = state.kind === 'ready' ? {...filter, to: state.result.window.to} : filter;
  const href = (next: UsageFilter, search = calls) => usageHref('calls', next, {calls: search, returnTo});
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const target = href({...selected, page: 1}, {
      status: String(fields.get('status')) || undefined,
      callId: String(fields.get('callId')).trim() || undefined,
    });
    if (location.hash === target) retry();
    else location.hash = target;
  }
  return <div className="workspace-report usage-report">
    <WorkspaceFilters filter={selected} onChange={next => { location.hash = href(next); }} onReset={() => {
      location.hash = href({...selected, page: 1, modelId: undefined, departmentId: undefined, employeeId: undefined}, {});
    }} />
    {returnTo && <div><a className="workspace-button" href={returnTo}>返回用量详情</a></div>}
    <section className="workspace-panel" aria-label="调用记录">
      <header className="workspace-panel-head"><h2>调用记录</h2>
        <small className="call-records-total">{state.kind === 'ready' && reportTotal(state.result) != null && `共 ${metric(state.result.total)} 条已采集记录`}</small>
        <form className="workspace-log-search workspace-panel-action" aria-label="查询调用记录" onSubmit={search}>
          <label className="workspace-select">状态<select key={calls.status} name="status" defaultValue={calls.status ?? ''}>
            <option value="">全部状态</option>
            {callStatuses.map(status => <option key={status} value={status}>{statusLabels[status]}</option>)}
          </select></label>
          <label className="workspace-select">调用 ID<input key={calls.callId} type="search" name="callId" defaultValue={calls.callId} spellCheck={false} /></label>
          <button type="submit" className="workspace-button">查询</button>
        </form>
      </header>
      <div className="workspace-panel-body">
        <ReportResults pending={state.kind === 'loading'}>
        {state.kind !== 'ready' ? <ReportProblem state={state} retry={retry}
          recentHref={href({...selected, from: undefined, to: undefined, period: undefined, page: 1})} /> : <>
          {state.result.items.length === 0 ? <ReportEmpty result={state.result} message="查询窗口内没有匹配的调用记录" /> :
            <div className="admin-table-scroll" role="region" aria-label="AI 调用日志表格" tabIndex={0}>
              <table className="usage-table workspace-table call-records-table"><thead><tr>
                {['调用 ID', '开始时间（UTC）', '员工', '调用时所属部门', '模型', '状态', '耗时', '内部估算费用'].map(label => <th key={label} scope="col">{label}</th>)}
              </tr></thead><tbody>{state.result.items.map(row => <tr key={row.call_id} data-call-id={row.call_id}>
                <th scope="row"><button type="button" className="workspace-table-link" onClick={() => {
                  setDetail(row);
                  dialog.current?.showModal();
                }}>{row.call_id} <span aria-hidden="true">↗</span></button></th>
                <td><time dateTime={row.started_at}>{displayTime(row.started_at)}</time></td>
                <td title={row.employee_id}>{row.employee_name || row.employee_id || '未知'}</td>
                <td title={row.department_id}>{row.department_name ?? row.department_id}</td>
                <td>{row.model_id}</td>
                <td><StatusPill tone={row.status === 'completed' ? 'good' : row.status === 'failed' ? 'warning' : 'neutral'}>
                  {statusText(row.status)}</StatusPill></td>
                <td>{duration(row)}</td><td>{callCost(row)}</td>
              </tr>)}</tbody></table>
            </div>}
          <ReportPages result={state.result} href={page => href({...selected, page})} />
        </>}
        </ReportResults>
      </div>
    </section>
    <dialog key={hash} ref={dialog} className="workspace-dialog" aria-labelledby="workspace-request-title">
      <header className="workspace-panel-head"><h2 id="workspace-request-title">请求详情</h2>
        <form method="dialog" className="workspace-panel-action"><button className="workspace-button">关闭</button></form>
      </header>
      {detail && <CallDetails row={detail} />}
    </dialog>
  </div>;
}

export function CallDetails({row}: {row: CallMetadata}) {
  const confirmed = row.usage_status === 'confirmed';
  const fields = [
    ['调用 ID', row.call_id], ['请求 ID', row.request_id ?? '未知'],
    ['排队等待', row.queue_wait_ms == null ? '未知' : `${metric(row.queue_wait_ms)} ms`], ['开始时间（UTC）', row.started_at], ['员工', row.employee_name ?? row.employee_id],
    ['调用时所属部门', row.department_name ?? row.department_id], ['模型', row.model_id], ['状态', statusText(row.status)],
    ['派发', row.dispatched ? '已派发' : '未派发'], ['耗时', duration(row)],
    ['错误分类', row.error_category && Object.hasOwn(errorLabels, row.error_category) ? errorLabels[row.error_category] : '—'],
    ['用量回执', confirmed ? '已确认' : row.usage_status === 'pending' ? '待确认' : '未知'],
    ['已确认输入 Token', metric(confirmed ? row.input_tokens : null)],
    ['已确认输出 Token', metric(confirmed ? row.output_tokens : null)],
    ['已确认总 Token', metric(confirmed ? row.total_tokens : null)],
    ['内部估算费用', callCost(row)], ['费率版本', row.price_version ?? '—'],
    ['输入单价（每百万 Token）', formatUsageCost(row.input_usd_per_million, '—')],
    ['输出单价（每百万 Token）', formatUsageCost(row.output_usd_per_million, '—')],
  ];
  return <dl className="workspace-request-fields">{fields.map(([label, value]) => <div key={label}>
    <dt>{label}</dt><dd>{value}</dd>
  </div>)}</dl>;
}
