import { useEffect, useState } from 'react';
import { PageNotice } from '@ajazz/ui';
import { AdminError } from '../api/adminHttp';
import type { UsageResult } from '../api/usage';
import { DataState } from '../components/DataState';
import type { FeaturePageProps } from '../shell/page';
import { forgetWindowEnd, rememberWindowEnd } from './usageFilters';
import './usage.css';

type ReportState<T> =
  | { kind: 'loading' }
  | { kind: 'error'; status?: number }
  | { kind: 'ready'; result: T };

export function useUsageReport<T extends Pick<UsageResult, 'window'>>(
  { signal, expire }: FeaturePageProps,
  params: string,
  load: (params: URLSearchParams, signal: AbortSignal) => Promise<T>,
) {
  const [state, setState] = useState<ReportState<T>>({ kind: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const active = AbortSignal.any([signal, controller.signal]);
    const hash = location.hash;
    const current = () => !active.aborted && location.hash === hash;
    load(new URLSearchParams(params), active).then(result => {
      if (!current()) return;
      rememberWindowEnd(hash, result.window.to);
      setState({ kind: 'ready', result });
    }).catch(error => {
      if (!current()) return;
      const status = error instanceof AdminError ? error.status : undefined;
      if (status === 401) expire();
      else setState({ kind: 'error', status });
    });
    return () => controller.abort();
  }, [signal, expire, params, load, attempt]);
  return {
    state,
    retry: () => {
      setState({ kind: 'loading' });
      setAttempt(value => value + 1);
    },
  };
}

export function ReportProblem({ state, retry, recentHref }: {
  state: Exclude<ReportState<unknown>, { kind: 'ready' }>;
  retry: () => void;
  recentHref: string;
}) {
  if (state.kind === 'loading') return <DataState kind="loading" />;
  // adminRequest exposes status only. The API uses 422 for invalid filters and windows.
  if (state.status === 422) return <div className="usage-report">
    <DataState kind="unavailable" title="查询条件超界或无效"
      message="原窗口可能已移出 30 天保留范围。请检查时间与筛选条件，或重新选择最近 30 天。" />
    <div><a className="quiet-admin-button" href={recentHref} onClick={event => {
      if (recentHref !== location.hash) return;
      event.preventDefault();
      forgetWindowEnd();
      location.reload();
    }}>使用最近 30 天</a></div>
  </div>;
  return <DataState kind="unavailable" title="读取失败" message="暂时无法读取用量账本，请重试。" retry={retry} />;
}

const count = new Intl.NumberFormat('zh-CN');
export const metric = (value: number | null) => value == null ? '未知' : count.format(value);

export function ReportPages({ result: { page, page_size, total }, href }: {
  result: UsageResult;
  href: (page: number) => string;
}) {
  const last = Math.max(1, Math.ceil(total / page_size));
  if (page === 1 && last === 1) return null;
  return <nav className="usage-pages" aria-label="结果分页">
    <span>第 {page} 页 / 共 {last} 页</span>
    {page > 1 && <a className="quiet-admin-button" href={href(page - 1)}>上一页</a>}
    {page < last && page < 1_000_000 && <a className="quiet-admin-button" href={href(page + 1)}>下一页</a>}
  </nav>;
}

const coverageLabels = {
  complete: '窗口已覆盖',
  partial: '部分覆盖 · 数据仅反映已采集的记录',
  unavailable: '覆盖不可用 · 无法核实该窗口的数据完整性',
};

export function ReportCoverage({ result: { coverage, window } }: { result: UsageResult }) {
  return <div className="usage-coverage" aria-label="查询窗口与数据覆盖">
    <p>查询窗口（{window.timezone}，含起点、不含终点） <time dateTime={window.from}>{window.from}</time> 至 <time dateTime={window.to}>{window.to}</time></p>
    <p>数据来源 AJAZZ 员工调用账本 · 采集起点 {coverage.collecting_since ?? '未知'} · 采集截至 {coverage.projected_through ?? '未知'}</p>
    <PageNotice tone={coverage.status === 'complete' ? 'info' : 'warning'}>
      {coverageLabels[coverage.status]}{coverage.has_gaps ? ' · 存在采集缺口' : ''}
    </PageNotice>
  </div>;
}

export function ReportEmpty({ result, message }: { result: UsageResult; message: string }) {
  const title = result.total > 0 ? '本页暂无匹配记录' : result.coverage.status === 'complete'
    ? message : '当前覆盖范围内暂无匹配记录';
  return <DataState kind="empty" title={title} />;
}
