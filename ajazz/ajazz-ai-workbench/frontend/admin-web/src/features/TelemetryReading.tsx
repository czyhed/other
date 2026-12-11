import {useLayoutEffect, useState, type ReactNode} from 'react';
import {AdminError} from '../api/adminHttp';
import type {Reading} from '../api/telemetry';
import {DataState} from '../components/DataState';
import type {FeaturePageProps} from '../shell/page';
import './telemetry.css';

type Result<T> = {kind: 'loading' | 'error' | 'forbidden'} | {kind: 'ready'; data: T};
export function useTelemetryReading<T>(read: (signal: AbortSignal) => Promise<T>, {signal, expire}: FeaturePageProps) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Result<T>>({kind:'loading'});
  useLayoutEffect(() => {
    const controller = new AbortController();
    const request = AbortSignal.any([signal, controller.signal]);
    setResult({kind:'loading'});
    read(request).then(data => {
      if (!request.aborted) setResult({kind:'ready', data});
    }).catch(error => {
      if (request.aborted) return;
      if (error instanceof AdminError && error.status === 401) { expire(); return; }
      setResult({kind:error instanceof AdminError && error.status === 403 ? 'forbidden' : 'error'});
    });
    return () => controller.abort();
  }, [read, signal, expire, attempt]);
  return {result, refresh: () => setAttempt(n => n + 1)};
}

const number = new Intl.NumberFormat('zh-CN');
const usd = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 8});
const minimumVisibleCost = 1e-8;
export const metricValue = (value: number | null) => value === null ? '暂无数据' : number.format(value);
export function costValue(value: number | null | undefined) {
  if (value == null) return '暂无数据';
  if (value > 0 && value < minimumVisibleCost) return `< ${usd.format(minimumVisibleCost)}`;
  return usd.format(value);
}
export const unpricedCallsLabel = (value: number | null | undefined) =>
  value == null ? '未计价调用数未知' : `${metricValue(value)} 次调用未计价`;
export const utcTime = (value: string) => new Date(value).toISOString().slice(0, 19).replace('T', ' ') + ' UTC';

export function ReadingBody<T extends Reading>({result, subject, children}: {
  result: Result<T>; subject: string; children: (data: T) => ReactNode;
}) {
  if (result.kind === 'loading') return <DataState kind="loading" message={`正在读取${subject}。`} />;
  if (result.kind === 'forbidden') return <DataState kind="forbidden" message={`当前账号无法读取${subject}。`} />;
  if (result.kind !== 'ready') return <DataState kind="unavailable" title="读取失败" message={`无法读取${subject}，请刷新重试。`} />;
  const {data} = result;
  const verified = data.scope === 'dedicated';
  return <>
    <div className="reading-meta" role="status">
      <strong>{verified ? '专用范围已核实' : '范围尚未核实'}</strong>
      <span>读取时间　{data.read_at ? <time dateTime={data.read_at}>{utcTime(data.read_at)}</time> : '未知'}</span>
    </div>
    {!verified || data.state === 'unavailable' ? <DataState kind="unavailable" message={verified ?
      `本次读取未取得可展示的${subject}。` : `尚无法确认${subject}属于本工作台的专用范围。`} /> : <>
      {data.state === 'partial' && <p role="status" className="roster-feedback">部分可用 · 仅展示本次读取已确认的数据。</p>}
      {children(data)}
    </>}
  </>;
}
