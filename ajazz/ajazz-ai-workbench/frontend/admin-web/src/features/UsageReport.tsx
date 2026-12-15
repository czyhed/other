import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AdminError } from '../api/adminHttp';
import type { UsageResult } from '../api/usage';
import { DataState } from '../components/DataState';
import type { FeaturePageProps } from '../shell/page';
import { forgetWindowEnd, rememberWindowEnd } from './usageFilters';
import './usage.css';

export type ReportState<T> =
  | { kind: 'loading' }
  | { kind: 'forbidden' }
  | { kind: 'error'; status?: number }
  | { kind: 'ready'; result: T };

export function useUsageReport<T extends Pick<UsageResult, 'window'>>(
  { signal, expire, hash }: FeaturePageProps,
  params: string,
  load: (params: URLSearchParams, signal: AbortSignal) => Promise<T>,
) {
  const [attempt, setAttempt] = useState(0);
  const request = useMemo(() => ({hash}), [hash, signal, expire, params, load, attempt]);
  const [reading, setReading] = useState<{request: typeof request; state: ReportState<T>}>(
    {request, state: {kind: 'loading'}},
  );
  useEffect(() => {
    const controller = new AbortController();
    const active = AbortSignal.any([signal, controller.signal]);
    const current = () => !active.aborted && location.hash === hash;
    load(new URLSearchParams(params), active).then(result => {
      if (!current()) return;
      rememberWindowEnd(hash, result.window.to);
      setReading({request, state: {kind: 'ready', result}});
    }).catch(error => {
      if (!current()) return;
      const status = error instanceof AdminError ? error.status : undefined;
      if (status === 401) expire();
      else setReading({request, state: status === 403 ? {kind: 'forbidden'} : {kind: 'error', status}});
    });
    return () => controller.abort();
  }, [signal, expire, hash, params, load, request]);
  const state: ReportState<T> = reading.request === request ? reading.state : {kind: 'loading'};
  return {
    state,
    previousResult: reading.request.hash === hash && state.kind === 'loading' && reading.state.kind === 'ready' ? reading.state.result : undefined,
    retry: () => setAttempt(value => value + 1),
  };
}

export function ReportResults({pending, children}: {pending: boolean; children: ReactNode}) {
  const node = useRef<HTMLDivElement>(null);
  const height = useRef<number>(0);
  useLayoutEffect(() => {
    const frame = node.current;
    if (!frame || pending) return;
    const measure = () => { height.current = frame.getBoundingClientRect().height; };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(frame);
    return () => observer.disconnect();
  }, [pending]);
  return <div ref={node} className="report-results" aria-busy={pending}
    style={{minBlockSize: pending ? height.current : undefined}}>{children}</div>;
}

export function ReportProblem({ state, retry, recentHref }: {
  state: Exclude<ReportState<unknown>, { kind: 'ready' }>;
  retry: () => void;
  recentHref: string;
}) {
  if (state.kind === 'loading') return <DataState kind="loading" />;
  if (state.kind === 'forbidden') return <DataState kind="forbidden" />;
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
export const pricingCoverage = (unpriced: number | null | undefined) =>
  unpriced == null ? '计价覆盖未知' : `${metric(unpriced)} 次未计价`;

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

export function reportTotal(result?: UsageResult) {
  return result && (result.total > 0 || result.coverage.status === 'complete') ? result.total : null;
}

export function ReportEmpty({ result, message }: { result: Pick<UsageResult, 'coverage'> & {total?: number}; message: string }) {
  if (!result.total && result.coverage.status === 'unavailable') return <DataState kind="unavailable" title="采集覆盖不可用" />;
  const title = result.total ? '本页暂无匹配记录' : result.coverage.status === 'complete'
    ? message : '当前覆盖范围内暂无匹配记录';
  return <DataState kind="empty" title={title} />;
}
