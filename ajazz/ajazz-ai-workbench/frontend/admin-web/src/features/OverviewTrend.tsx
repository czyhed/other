import { useState } from 'react';
import type { Overview } from '../api/telemetry';
import { DataState } from '../components/DataState';
import { costValue, metricValue, utcTime } from './TelemetryReading';

export type Bucket = NonNullable<Overview['bucket']>;
type TrendRow = { time: string; value: number | null; parts?: [number, number] };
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

export function TrendChart({ rows, bucket, cutoff, unit, chart, source }: {
  rows: TrendRow[]; bucket: Bucket; cutoff?: string | null; unit: 'usd' | 'tokens';
  chart: 'area' | 'bar'; source: string;
}) {
  const [hovered, setHovered] = useState<TrendRow | null>(null);
  const [focused, setFocused] = useState<TrendRow | null>(null);
  const [showTable, setShowTable] = useState(false);
  if (!rows.length) return <div className="workspace-panel-body"><DataState kind="empty" title="暂无分时数据" /></div>;
  const sorted = [...rows].sort((a, b) => Date.parse(a.time) - Date.parse(b.time));
  const active = hovered ?? focused;
  const hourly = bucket === 'hour';
  const timeLabel = (row: TrendRow) => bucketTime(row.time).slice(hourly ? 11 : 5, hourly ? 16 : 10);
  const format = (value: number | null) => unit === 'usd' ? costValue(value) : metricValue(value);
  const axisLabel = (value: number) => unit === 'usd' ? costValue(value) : compact.format(value);
  const end = cutoff ? Date.parse(cutoff) : Infinity;
  const future = (row: TrendRow) => Date.parse(row.time) >= end;
  const text = (row: TrendRow) => future(row) ? '未到时段' : format(row.value);
  const describe = (row: TrendRow) => `${bucketTime(row.time)} · ${text(row)}${row.parts ?
    `（输入 ${format(row.parts[0])}，输出 ${format(row.parts[1])}）` : ''}`;
  const starts = sorted.map(row => hourly ? Date.parse(row.time) : Date.parse(`${row.time.slice(0, 10)}T00:00:00Z`));
  const step = durations[bucket];
  const span = starts.at(-1)! - starts[0] + step;
  const width = 100 * step / span;
  const maximum = Math.max(0, ...sorted.map(row => future(row) ? 0 : row.value ?? 0));
  const height = (value: number) => maximum > 0 ? 100 * value / maximum : 0;
  const points = sorted.map((row, index) => ({row, left: 100 * (starts[index] - starts[0]) / span}));
  const segments: {x: number; y: number}[][] = [];
  if (chart === 'area') points.forEach(({row, left}, index) => {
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
  return <figure className="bucket-chart workspace-chart" aria-label={`${bucketNames[bucket]}${unit === 'usd' ? '费用趋势' : 'Token 趋势'}`}>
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
            chart === 'area' ? <span className="bucket-point" style={{bottom: `${height(row.value)}%`}} /> :
            row.value === 0 ? <span className="bucket-zero" /> : row.parts && <span className="workspace-stack">
              <span className="workspace-stack-in" style={{height: `${height(row.parts[0])}%`}} />
              <span className="workspace-stack-out" style={{height: `${height(row.parts[1])}%`}} />
            </span>)}
        </div>)}
        {chart === 'area' && <svg className="bucket-line" width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          {area && <path className="bucket-area" d={area} />}
          <path className="bucket-stroke" d={line} vectorEffect="non-scaling-stroke" />
        </svg>}
      </div>
      <div className="bucket-endpoints" aria-hidden="true">{ticks.map(({row, left}) => <span key={row.time}
        className="workspace-tick" style={{left: `${left + width / 2}%`}}>{timeLabel(row)}</span>)}</div>
    </div>
    <figcaption className="workspace-chart-tools">
      {chart === 'bar' && <span className="workspace-legend"><span>输入 Token</span><span>输出 Token</span></span>}
      {sorted.some(row => row.value === null && !future(row)) && <small>× 表示该时段暂无数据</small>}
      <button type="button" className="workspace-button" aria-expanded={showTable} onClick={() => setShowTable(value => !value)}>数据表</button>
    </figcaption>
    {showTable && <div className="admin-table-scroll" role="region" aria-label="分时数据" tabIndex={0}>
      <table className="usage-table"><thead><tr><th scope="col">时段起点</th><th scope="col">{unit === 'usd' ? '估算费用（USD）' : '已确认 Token'}</th>
        {chart === 'bar' && <><th scope="col">输入 Token</th><th scope="col">输出 Token</th></>}</tr></thead>
        <tbody>{sorted.map(row => <tr key={row.time}><th scope="row">{bucketTime(row.time)}</th><td>{text(row)}</td>
          {chart === 'bar' && <><td>{format(row.parts?.[0] ?? null)}</td><td>{format(row.parts?.[1] ?? null)}</td></>}
        </tr>)}</tbody></table>
    </div>}
  </figure>;
}
