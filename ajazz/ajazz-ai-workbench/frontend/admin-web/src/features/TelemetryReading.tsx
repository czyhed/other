import {useCallback, useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {AdminError} from '../api/adminHttp';
import type {Reading} from '../api/telemetry';
import {DataState} from '../components/DataState';
import type {FeaturePageProps} from '../shell/page';
import './telemetry.css';

type Result<T> = {kind: 'loading' | 'error' | 'forbidden'} | {kind: 'ready'; data: T};
export function useTelemetryReading<T>(read: (signal: AbortSignal) => Promise<T>, {signal, expire, hash}: FeaturePageProps, live = false) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Result<T>>({kind:'loading'});
  const foreground = useRef(false);
  const load = useCallback(async (controller: AbortController) => {
    const request = AbortSignal.any([signal, controller.signal]);
    try {
      const data = await read(request);
      if (!request.aborted) setResult({kind:'ready', data});
    } catch (error) {
      if (request.aborted) return;
      if (error instanceof AdminError && error.status === 401) { expire(); return; }
      setResult({kind:error instanceof AdminError && error.status === 403 ? 'forbidden' : 'error'});
    }
  }, [read, signal, expire]);
  useLayoutEffect(() => {
    const controller = new AbortController();
    foreground.current = true;
    setResult({kind:'loading'});
    void load(controller).finally(() => {
      if (!controller.signal.aborted) foreground.current = false;
    });
    return () => controller.abort();
  }, [load, attempt]);
  useLayoutEffect(() => {
    if (!live || signal.aborted) return;
    let pending: AbortController | undefined;
    const cancel = () => { pending?.abort(); pending = undefined; };
    const onVisibility = () => { if (document.hidden) cancel(); };
    const timer = window.setInterval(() => {
      if (document.hidden || location.hash !== hash || signal.aborted || foreground.current || pending) return;
      const controller = pending = new AbortController();
      // Leave the last reading on screen until we have a result for the same query.
      void load(controller).finally(() => { if (pending === controller) pending = undefined; });
    }, 15_000);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
      cancel();
    };
  }, [live, load, attempt, signal, hash]);
  return {result, refresh: () => setAttempt(n => n + 1)};
}

const number = new Intl.NumberFormat('zh-CN');
const usd = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 8});
const cny = new Intl.NumberFormat('zh-CN', {style: 'currency', currency: 'CNY', currencyDisplay: 'narrowSymbol', maximumFractionDigits: 8});
const minimumVisibleCost = 1e-8;
export const metricValue = (value: number | null) => value === null ? '暂无数据' : number.format(value);
export function costValue(value: number | null | undefined, unit: 'usd' | 'cny' = 'usd') {
  const formatter = unit === 'cny' ? cny : usd;
  if (value == null) return '暂无数据';
  if (value > 0 && value < minimumVisibleCost) return `< ${formatter.format(minimumVisibleCost)}`;
  return formatter.format(value);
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
