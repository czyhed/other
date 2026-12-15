import { useId, useRef, useState, type ComponentProps } from 'react';
import type { Overview } from '../api/telemetry';
import { DataState } from '../components/DataState';
import { costValue, metricValue, utcTime } from './TelemetryReading';
import { metric } from './UsageReport';

type Bucket = NonNullable<Overview['bucket']>;
type TrendRow = { time: string; value: number | null };
type TrendForm = 'area' | 'bar' | 'line';
const measures = {
  cny: {trend: '费用趋势', column: '估算费用（CNY）'},
  usd: {trend: '费用趋势', column: '估算费用（USD）'},
  tokens: {trend: 'Token 趋势', column: '已确认 Token'},
  calls: {trend: '整体调用趋势', column: '调用次数'},
};
const bucketNames = {hour: '按小时', day: '按日', week: '按周'};
const hour = 3_600_000;
const durations = {hour, day: 24 * hour, week: 168 * hour};
const compact = new Intl.NumberFormat('zh-CN', {notation: 'compact', maximumFractionDigits: 1});

// Display the source calendar date. Gateway midnight may still be the previous day in UTC.
function bucketTime(value: string) {
  const match = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/i.exec(value);
  if (!match) return utcTime(value);
  const offset = match[3].toUpperCase() === 'Z' ? '' : match[3].replace(/^([+-]\d{2}):?(\d{2})$/, '$1:$2');
  return `${match[1]} ${match[2]} UTC${offset}`;
}

const trendForms = [['bar', '柱状图'], ['area', '面积图'], ['line', '折线图']] as const;
const modelViews = [['trend', '整体趋势'], ['distribution', '调用次数分布'], ['rank', '调用次数排行']] as const;

function ChartOptions<T extends string>({label, options, selected, onSelect}: {
  label: string; options: readonly (readonly [T, string])[]; selected: T; onSelect: (value: T) => void;
}) {
  return <div className="workspace-segment overview-chart-options" role="group" aria-label={label}>
    {options.map(([value, text]) => <button key={value} type="button" aria-pressed={value === selected}
      onClick={() => onSelect(value)}>{text}</button>)}
  </div>;
}

export function ConsumptionTrend({data, unit, pending}: {
  data?: Omit<ComponentProps<typeof TrendChart>, 'unit' | 'chart'>;
  unit: 'usd' | 'cny' | 'tokens'; pending?: boolean;
}) {
  const [chart, setChart] = useState<TrendForm>('area');
  return <section className="workspace-panel" aria-label="全平台消耗趋势">
    <header className="workspace-panel-head">
      <h2>全平台消耗趋势</h2><small>{measures[unit].column}</small>
      <ChartOptions label="消耗分布图类型" options={trendForms} selected={chart} onSelect={setChart} />
    </header>
    {data ? <TrendChart {...data} unit={unit} chart={chart} /> : <div className="workspace-panel-body">
      {unit !== 'tokens' ? <DataState kind="empty" title="暂无分时数据" /> : <DataState kind={pending ? 'loading' : 'unavailable'} />}
    </div>}
  </section>;
}

export function ModelCallAnalysis({overview}: {overview: Overview}) {
  const [view, setView] = useState<(typeof modelViews)[number][0]>('trend');
  const {bucket, series, read_at, models} = overview;
  return <section className="workspace-panel" aria-label="模型调用分析">
    <header className="workspace-panel-head">
      <h2>模型调用分析</h2><small>{view === 'trend' ? 'Magpie 整体调用 · 次' : '已公开模型 · 次'}</small>
      <ChartOptions label="模型调用分析视图" options={modelViews} selected={view} onSelect={setView} />
    </header>
    {view === 'trend' ? <>
      {!models?.length && <p className="workspace-panel-body overview-model-note">未提供模型聚合</p>}
      {bucket ? <TrendChart rows={series.map(({time, calls}) => ({time, value: calls}))}
        bucket={bucket} cutoff={read_at} unit="calls" chart="line" source="Magpie 源时区 · 调用次数" /> :
        <div className="workspace-panel-body"><DataState kind="empty" title="暂无分时数据" /></div>}
    </> : <ModelCalls models={models} distribution={view === 'distribution'} />}
  </section>;
}

function ModelCalls({models, distribution}: {models: Overview['models']; distribution: boolean}) {
  const [hovered, setHovered] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const active = models?.find(({id}) => id === (hovered ?? focused));
  if (!models?.length) return <div className="workspace-panel-body"><DataState kind="empty" title="未提供模型聚合" /></div>;
  // Nonnegative counts sort ahead of unknowns, including a measured zero.
  const ranked = [...models].sort((a, b) => (b.calls ?? -1) - (a.calls ?? -1) || a.id.localeCompare(b.id));
  const maximum = ranked[0].calls ?? 0;
  return <div className="workspace-panel-body">{distribution ? <>
    <div className="chart-detail overview-model-note">{active ?
      <span role="tooltip">{active.id} · {active.calls == null ? '调用次数未知' : `${metric(active.calls)} 次调用`}</span> :
      <span>仅展示已公开的模型聚合；不代表平台全部调用。</span>}
    </div>
    <ul className="overview-model-bars" aria-label="调用次数分布">
      {ranked.map(({id, calls}) => <li key={id} tabIndex={0}
        onMouseEnter={() => setHovered(id)} onMouseLeave={() => setHovered(null)}
        onFocus={() => setFocused(id)} onBlur={() => setFocused(null)}>
        <strong>{id}</strong>
        <span className="overview-model-track" aria-hidden="true">
          {calls != null && <span className="overview-model-bar" style={{width: maximum ? `${100 * calls / maximum}%` : 0}} />}
        </span>
        <span className="overview-model-count">{metric(calls)}</span>
      </li>)}
    </ul>
  </> :
    <div className="admin-table-scroll" role="region" aria-label="调用次数排行" tabIndex={0}>
      <table className="usage-table workspace-table overview-model-rank">
        <thead><tr><th scope="col">模型</th><th scope="col" aria-sort="descending">调用次数</th></tr></thead>
        <tbody>{ranked.map(({id, calls}) => <tr key={id}><th scope="row">{id}</th><td>{metric(calls)}</td></tr>)}</tbody>
      </table>
    </div>}
  </div>;
}

function TrendChart({ rows, bucket, cutoff, unit, chart, source }: {
  rows: TrendRow[]; bucket: Bucket; cutoff?: string | null; unit: keyof typeof measures;
  chart: TrendForm; source: string;
}) {
  const [hovered, setHovered] = useState<TrendRow | null>(null);
  const [focused, setFocused] = useState<TrendRow | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const caption = useId();
  if (!rows.length) return <div className="workspace-panel-body"><DataState kind="empty" title="暂无分时数据" /></div>;
  const sorted = [...rows].sort((a, b) => Date.parse(a.time) - Date.parse(b.time));
  const active = hovered ?? focused;
  const hourly = bucket === 'hour';
  const timeLabel = (row: TrendRow) => bucketTime(row.time).slice(hourly ? 11 : 5, hourly ? 16 : 10);
  const money = unit === 'usd' || unit === 'cny';
  const format = (value: number | null) => money ? costValue(value, unit) : unit === 'tokens' ? metricValue(value) : metric(value);
  const axisLabel = (value: number) => money ? format(value) : compact.format(value);
  const end = cutoff ? Date.parse(cutoff) : Infinity;
  const future = (row: TrendRow) => Date.parse(row.time) >= end;
  const text = (row: TrendRow) => future(row) ? '未到时段' : format(row.value);
  const describe = (row: TrendRow) => `${bucketTime(row.time)} · ${text(row)}`;
  const starts = sorted.map(row => hourly ? Date.parse(row.time) : Date.parse(`${row.time.slice(0, 10)}T00:00:00Z`));
  const step = durations[bucket];
  const span = starts.at(-1)! - starts[0] + step;
  const width = 100 * step / span;
  const maximum = Math.max(0, ...sorted.map(row => future(row) ? 0 : row.value ?? 0));
  const height = (value: number) => maximum > 0 ? 100 * value / maximum : 0;
  const points = sorted.map((row, index) => ({row, left: 100 * (starts[index] - starts[0]) / span}));
  const segments: {x: number; y: number}[][] = [];
  if (chart !== 'bar') points.forEach(({row, left}, index) => {
    if (future(row) || row.value === null) return;
    const previous = sorted[index - 1];
    if (!previous || future(previous) || previous.value === null || starts[index] - starts[index - 1] !== step) segments.push([]);
    segments.at(-1)!.push({x: left + width / 2, y: 100 - height(row.value)});
  });
  const trace = (segment: {x: number; y: number}[]) => segment.map(({x, y}) => `${x} ${y}`).join(' L ');
  const line = segments.map(segment => `M ${trace(segment)}`).join(' ');
  const area = segments.filter(segment => segment.length > 1).map(segment =>
    `M ${segment[0].x} 100 L ${trace(segment)} L ${segment.at(-1)!.x} 100 Z`).join(' ');
  const ticks = points.filter((_, i) => i === 0 || i === points.length - 1 || (points.length >= 5 && i % Math.ceil((points.length - 1) / 4) === 0));
  return <figure className="bucket-chart workspace-chart" aria-label={`${bucketNames[bucket]}${measures[unit].trend}`}>
    <div className="chart-detail">{active ? <span role="tooltip">{describe(active)}</span> :
      <span>{bucketNames[bucket]} · {source}</span>}</div>
    <div className="chart-area">
      <div className="chart-axis" aria-hidden="true">
        <span>{maximum > 0 && axisLabel(maximum)}</span>
        {maximum > 0 && <span className="chart-axis-mid">{axisLabel(maximum / 2)}</span>}
        <span>{axisLabel(0)}</span>
      </div>
      <div className={`bucket-plot bucket-plot-${chart}`}>
        {points.map(({row, left}) => <div className={future(row) ? 'bucket-target bucket-future' : 'bucket-target'}
          key={row.time} tabIndex={0} role="img" aria-label={describe(row)} style={{left: `${left}%`, width: `${width}%`}}
          onMouseEnter={() => setHovered(row)} onMouseLeave={() => setHovered(null)}
          onFocus={() => setFocused(row)} onBlur={() => setFocused(null)}>
          {!future(row) && (row.value === null ? <span className="bucket-missing" aria-hidden="true">×</span> :
            chart !== 'bar' ? <span className="bucket-point" style={{bottom: `${height(row.value)}%`}} /> :
            row.value === 0 ? <span className="bucket-zero" /> : <span className="bucket-bar" style={{height: `${height(row.value)}%`}} />)}
        </div>)}
        {chart !== 'bar' && <svg className="bucket-line" width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          {chart === 'area' && area && <path className="bucket-area" d={area} />}
          <path className="bucket-stroke" d={line} vectorEffect="non-scaling-stroke" />
        </svg>}
      </div>
      <div className="bucket-endpoints" aria-hidden="true">{ticks.map(({row, left}) => <span key={row.time}
        className="workspace-tick" style={{left: `${left + width / 2}%`}}>{timeLabel(row)}</span>)}</div>
    </div>
    <figcaption className="workspace-chart-tools">
      {sorted.some(row => row.value === null && !future(row)) && <small>× 表示该时段暂无数据</small>}
      <button type="button" className="workspace-button" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>数据表</button>
    </figcaption>
    <dialog ref={dialog} className="workspace-dialog" aria-labelledby={caption}>
      <header className="workspace-panel-head"><h2 id={caption}>{measures[unit].trend}数据表</h2>
        <form method="dialog" className="workspace-panel-action"><button className="workspace-button">关闭</button></form>
      </header>
      <div className="workspace-panel-body"><div className="admin-table-scroll" role="region" aria-label="分时数据" tabIndex={0}>
        <table className="usage-table"><thead><tr><th scope="col">时段起点</th><th scope="col">{measures[unit].column}</th></tr></thead>
          <tbody>{sorted.map(row => <tr key={row.time}><th scope="row">{bucketTime(row.time)}</th><td>{text(row)}</td></tr>)}</tbody>
        </table>
      </div></div>
    </dialog>
  </figure>;
}
