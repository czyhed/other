import {useCallback, useLayoutEffect, useRef, useState} from 'react';
import {getMaskingRecords, getMaskingSummary, maskingFilters,
  type MaskingFilter, type MaskingFilters, type MaskingRecord, type MaskingSummary} from '../api/gatewayMasking';
import {DataState, LoadingHint} from '../components/DataState';
import {V3PanelHead, V3Table, V3Tabs} from '../features/AdminV3';
import {metricValue, useTelemetryReading, utcTime} from '../features/TelemetryReading';
import type {FeaturePageProps} from '../shell/page';
import {MaskingFlow} from './MaskingFlow';
import {clock, dayLabel, kindName, MaskingRequest, RouteName, sourceName} from './MaskingRequest';
import './gateway-masking.css';

const periods = [['7', '近 7 天'], ['30', '近 30 天']] as const;
const views = [['requests', '按请求'], ['values', '按命中值']] as const;
const filterLabels: Record<MaskingFilter, string> = {agent: '客户端', provider: '提供商', by: '检测来源', kind: '脱敏类型'};
function filterLabel(name: MaskingFilter, value: string) {
  return name === 'kind' ? kindName(value) : name === 'by' ? sourceName(value) : value;
}

export function GatewayMasking(props: FeaturePageProps) {
  const [days, setDays] = useState<'7' | '30'>('7');
  const [view, setView] = useState<'requests' | 'values'>('requests');
  const [selection, setSelection] = useState<Selection>();
  const selected = !!selection;
  const [filters, setFilters] = useState<MaskingFilters>({});
  const [cursors, setCursors] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const [flowOpen, setFlowOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  function filter(name: MaskingFilter, value: string) {
    setView('requests');
    if ((filters[name] ?? '') === value) return;
    setFilters({...filters, [name]: value});
    setCursors([]);
  }
  const read = useCallback((signal: AbortSignal) => getMaskingSummary(days, signal), [days]);
  const {result, refresh} = useTelemetryReading(read, props, !selected);
  const summary = result.kind === 'ready' ? result.data : undefined;
  return <div className="v3-view mask-observation">
    {!selected && <section className="v3-card" aria-labelledby="mask-summary-title">
      <V3PanelHead id="mask-summary-title" title="脱敏概览" icon="activity" note="Magpie 网关" action={<div className="v3-unit">
        <V3Tabs label="脱敏统计周期" items={periods} value={days} onChange={setDays} />
        <button type="button" className="v3-btn" onClick={refresh} disabled={result.kind === 'loading'}>刷新概览</button>
      </div>} />
      <div className="mask-overview">
        {summary ? <Summary data={summary} filters={filters} filter={filter}
          flow={{open: flowOpen, change: setFlowOpen}} scan={{open: scanOpen, change: setScanOpen}} /> :
          <ObservationState kind={result.kind} subject="脱敏观测" retry={refresh} />}
      </div>
    </section>}
    <section className={selected ? undefined : "mask-records"} aria-label="脱敏记录">
      {!selected && <V3PanelHead id="mask-records-title" title="脱敏记录" icon="file" steel
        action={<V3Tabs label="脱敏记录视图" items={views} value={view} onChange={setView} />} />}
      {view === 'requests' ? <Requests {...props} summary={summary} selection={selection} select={setSelection}
        filters={filters} filter={filter} cursors={cursors} setCursors={setCursors} search={search} setSearch={setSearch} /> :
        summary ? <SeenValues data={summary} /> : <ObservationState kind={result.kind} subject="命中值统计" retry={refresh} />}
    </section>
  </div>;
}

function ObservationState({kind, subject, retry}: {kind: string; subject: string; retry: () => void}) {
  if (kind === 'loading') return <LoadingHint className="mask-state" />;
  if (kind === 'forbidden') return <DataState kind="forbidden" message={`当前账号无法读取${subject}。`} />;
  return <DataState kind="unavailable" title={`${subject}暂不可用`} retry={retry} />;
}

type Filtering = {filters: MaskingFilters; filter: (name: MaskingFilter, value: string) => void};
type Selection = {rows: MaskingRecord[]; index: number};

type Disclosure = {open: boolean; change: (open: boolean) => void};

function Summary({data, filters, filter, flow, scan}: {data: MaskingSummary; flow: Disclosure; scan: Disclosure} & Filtering) {
  return <>
    <dl className="mask-metrics">
      <div className="mask-metric-primary"><dt>脱敏次数</dt><dd>{metricValue(data.n)}</dd></div>
      <div><dt>记录请求</dt><dd>{metricValue(data.requests)}</dd></div>
      <div><dt>不同命中值</dt><dd>{metricValue(data.distinct)}</dd></div>
      <div><dt>回复还原次数</dt><dd>{metricValue(data.restored)}</dd></div>
    </dl>
    {data.n === 0 && data.requests === 0 && <p className="v3-terms" role="status">
      本期未记录脱敏命中。这里只统计 Magpie 原生脱敏记录，网关总请求数见平台概览。可在 Magpie Web 核对脱敏开关和匹配规则。
    </p>}
    <Trend days={data.days} />
    <div className="mask-breakdowns">
      <MaskingFlow agents={data.agents} providers={data.providers} filters={filters} onFilter={filter}
        expanded={flow.open} onExpand={flow.change} />
      <KindShares rows={data.kinds} />
    </div>
    {!!data.checked.length && <details className="mask-data-details" open={scan.open}
      onToggle={event => scan.change(event.currentTarget.open)}>
      <summary>扫描统计</summary>
      <V3Table label="扫描统计" columns={['客户端', ['检查请求', 'numeric'], ['命中请求', 'numeric'], ['全量扫描', 'numeric']]}>
        {data.checked.map(row => <tr key={row.name}><td>{row.name || '未标记'}</td>
          <td className="v3-numeric">{metricValue(row.looked)}</td><td className="v3-numeric">{metricValue(row.masked)}</td>
          <td className="v3-numeric">{metricValue(row.whole)}</td></tr>)}
      </V3Table>
    </details>}
  </>;
}

function Trend({days}: {days: MaskingSummary['days']}) {
  const max = Math.max(1, ...days.map(day => day.n));
  return <figure className="mask-trend">
    <figcaption><strong>每日脱敏次数</strong><small>网关本地日期</small></figcaption>
    <div className="mask-chart">
      <div className="mask-chart-scale" aria-hidden="true"><span>{metricValue(max)}</span><span>0</span></div>
      <div className="mask-chart-bars">
        {days.map(day => {
          const label = `${day.day} · ${metricValue(day.n)} 次`;
          return <div key={day.day} role="img" aria-label={label} title={label}>
            <span style={{height: day.n ? `max(2px, ${100 * day.n / max}%)` : 0}} />
          </div>;
        })}
      </div>
    </div>
    <div className="mask-chart-dates" aria-hidden="true"><span>{days[0].day}</span>
      {days.length > 1 && <span>{days.at(-1)!.day}</span>}
    </div>
  </figure>;
}

function KindShares({rows}: {rows: MaskingSummary['kinds']}) {
  const max = rows.reduce((largest, row) => Math.max(largest, row.n), 1);
  return <div className="mask-share"><h3>脱敏类型</h3>
    {rows.length ? <ul>{rows.map(row => <li key={row.name}>
      <span>{kindName(row.name)}</span><span>{metricValue(row.n)}</span>
      <span className="mask-share-track" aria-hidden="true"><span style={{width: `${100 * row.n / max}%`}} /></span>
    </li>)}</ul> : <p>暂无命中</p>}
  </div>;
}

function SeenValues({data}: {data: MaskingSummary}) {
  return <V3Table label="命中值统计" columns={['脱敏类型', '检测来源', ['命中次数', 'numeric'], ['涉及请求', 'numeric'], '最近命中（UTC）']}
    empty={data.values.length ? undefined : '该周期暂无命中值'}>
    {data.values.map((value, index) => <tr key={index}><td>{kindName(value.kind)}</td><td>{sourceName(value.by)}</td>
      <td className="v3-numeric">{metricValue(value.n)}</td><td className="v3-numeric">{metricValue(value.requests)}</td>
      <td><time dateTime={value.last}>{utcTime(value.last)}</time></td></tr>)}
  </V3Table>;
}

function Requests(props: FeaturePageProps & Filtering & {
  summary?: MaskingSummary; selection?: Selection; select: (selection?: Selection) => void;
  cursors: string[]; setCursors: (cursors: string[]) => void; search: string; setSearch: (search: string) => void;
}) {
  const {selection, select, filters, filter, cursors, setCursors, search, setSearch} = props;
  const position = useRef<{key: string; top: number; main: number} | undefined>(undefined);
  useLayoutEffect(() => {
    const last = position.current;
    if (selection || !last) return;
    position.current = undefined;
    const target = document.querySelector<HTMLButtonElement>(`button[data-request="${last.key}"]`) ??
      document.querySelector<HTMLButtonElement>('button[data-request]');
    target?.focus({preventScroll:true});
    window.scrollTo(0, last.top);
    document.querySelector('main')?.scrollTo(0, last.main);
  }, [selection]);
  const before = cursors.at(-1);
  const read = useCallback((signal: AbortSignal) => getMaskingRecords(filters, before, signal), [filters, before]);
  const {result, refresh} = useTelemetryReading(read, props, !selection && !before);
  const data = result.kind === 'ready' ? result.data : undefined;
  const options: Record<MaskingFilter, string[]> = {
    agent: props.summary?.agents.map(row => row.name) ?? [],
    provider: props.summary?.providers.map(row => row.name) ?? [],
    by: Object.keys(props.summary?.by ?? {}),
    kind: props.summary?.kinds.map(row => row.name) ?? [],
  };
  data?.records.forEach(row => {
    options.agent.push(row.agent);
    options.provider.push(row.provider);
    row.values.forEach(value => {options.by.push(value.by); options.kind.push(value.kind);});
  });
  const query = search.trim().toLocaleLowerCase();
  const visible = data?.records.filter(row => !query ||
    [row.key, row.agent, row.provider, row.model, ...row.values.flatMap(v => [v.kind, kindName(v.kind), v.by, sourceName(v.by)])]
      .some(value => value.toLocaleLowerCase().includes(query))) ?? [];
  const next = data?.more ? data.records.at(-1)?.key : undefined;
  const active = maskingFilters.filter(name => !!filters[name]);
  if (selection) {
    const {rows, index} = selection;
    const row = rows[index];
    return <MaskingRequest key={row.key} {...props} row={row} previous={rows[index - 1]} next={rows[index + 1]}
      select={key => {
        const index = rows.findIndex(item => item.key === key);
        if (index >= 0) select({rows, index});
      }} close={() => select()} />;
  }
  return <>
    <div className="mask-filters">
      <label>筛选本页<input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="客户端、提供商、模型或编号" /></label>
      {maskingFilters.map(name => <label key={name}>{filterLabels[name]}
        <select value={filters[name] ?? ''} onChange={event => filter(name, event.target.value)}>
          <option value="">全部</option>
          {[...new Set([filters[name] ?? '', ...options[name]])].filter(Boolean).map(value =>
            <option key={value} value={value}>{filterLabel(name, value)}</option>)}
        </select>
      </label>)}
      <button type="button" className="v3-btn" onClick={() => before ? setCursors([]) : refresh()}
        disabled={result.kind === 'loading'}>刷新记录</button>
    </div>
    {!!active.length && <div className="mask-filter-chips" role="group" aria-label="已应用筛选">
      {active.map(name => {
        const label = filterLabel(name, filters[name]!);
        return <button key={name} type="button" className="v3-btn" onClick={() => filter(name, '')}
          aria-label={`移除${filterLabels[name]}筛选：${label}`}>
          {filterLabels[name]}：{label} <span aria-hidden="true">×</span>
        </button>;
      })}
    </div>}
    {data ? <>
      <div className="mask-list" aria-label="脱敏请求列表" role="group">
        {!visible.length && <p className="mask-note">{query ? '本页无匹配请求' : '暂无脱敏请求'}</p>}
        {visible.map((row, i) => {
          const counts = new Map<string, number>();
          row.values.forEach(v => counts.set(v.kind, (counts.get(v.kind) ?? 0) + v.n));
          const date = dayLabel(row.t);
          return <div key={row.key}>
            {(!i || date !== dayLabel(visible[i - 1].t)) && <h3>{date}</h3>}
            <button type="button" className="mask-request" data-request={row.key} onClick={() => {
              position.current = {key: row.key, top: window.scrollY, main: document.querySelector('main')?.scrollTop ?? 0};
              // Keep detail navigation on the page the administrator clicked, even if a poll just settled.
              select({rows: visible, index: i});
            }}>
              <time dateTime={row.t} title={utcTime(row.t)}>{clock(row.t)}</time><RouteName row={row} />
              <span className="mask-chips">{row.blocked ? <small>已拦截</small> : [...counts].slice(0, 3).map(([kind, count]) =>
                <small key={kind}><i />{kindName(kind)} ×{metricValue(count)}</small>)}
                {counts.size > 3 && !row.blocked && <small>+{counts.size - 3}</small>}</span>
              <span>{metricValue(row.n)}</span><b aria-hidden="true">›</b>
            </button>
          </div>;
        })}
      </div>
      {(before || next) && <div className="v3-panel-content v3-dialog-actions" role="group" aria-label="脱敏请求分页">
        <button type="button" className="v3-btn" disabled={!before} onClick={() => setCursors(cursors.slice(0, -1))}>上一页</button>
        <span>第 {cursors.length + 1} 页</span>
        <button type="button" className="v3-btn" disabled={!next || next === before}
          onClick={() => {if (next) setCursors([...cursors, next]);}}>下一页</button>
      </div>}
    </> : <ObservationState kind={result.kind} subject="脱敏请求" retry={refresh} />}
  </>;
}
