import { Icon } from '@ajazz/ui';
import { useId, useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode, type Ref } from 'react';
import { formatUsageCost, type UsageAnalysis, type UsageAnalysisValue, type UsageDimension, type UsageTrend } from '../api/usage';
import { DataState, LoadingHint } from '../components/DataState';
import { metric, pricingCoverage, ReportEmpty, type ReportState } from './UsageReport';
import { usageModelName } from './modelName';
import { useWorkspaceLookups } from './WorkspaceFilters';
import './usage-charts.css';

type PlotMode = 'bar' | 'area';
type ChartMetric = 'spend' | 'calls';
type Coordinate = {x: number; y: number};
type Series = UsageAnalysis['series'][number] & {color: string};
const palette = ['#35bf77', '#1760ff', '#ff8a00', '#17c3ed', '#854eb3', '#d84a48'];
const compact = new Intl.NumberFormat('zh-CN', {notation: 'compact', maximumFractionDigits: 5});
const percent = new Intl.NumberFormat('zh-CN', {style: 'percent', maximumFractionDigits: 1});
const distributionMetrics = [['spend', '内部估算费用'], ['calls', '已派发请求数']] as const;
const distributionModes = [['bar', '柱状图'], ['area', '面积图']] as const;
const requestModes = [['area', '调用趋势'], ['bar', '调用次数分布'], ['rank', '调用次数排行']] as const;

export function UsageCharts({dimension, setDimension, state, totals}: {
  dimension: UsageDimension;
  setDimension: (value: UsageDimension) => void;
  state: ReportState<UsageTrend>;
  totals?: UsageTrend['totals'];
}) {
  const pending = state.kind === 'loading';
  const trend = state.kind === 'ready' ? state.result : undefined;
  const [selectedMetric, setSelectedMetric] = useState<ChartMetric>();
  const [distributionMode, setDistributionMode] = useState<PlotMode>('bar');
  const [requestMode, setRequestMode] = useState<PlotMode | 'rank'>('area');
  const spendPanel = useRef<HTMLElement>(null);
  const requestPanel = useRef<HTMLElement>(null);
  const [panelHeights, setPanelHeights] = useState<{spend?: number; requests?: number}>({});
  function selectDimension(next: UsageDimension) {
    if (next === dimension) return;
    if (trend?.analysis) setPanelHeights({
      spend: spendPanel.current?.getBoundingClientRect().height,
      requests: requestPanel.current?.getBoundingClientRect().height,
    });
    setDimension(next);
  }
  const {models, missing} = useWorkspaceLookups();
  // Only a loaded catalog can tell a retired model from one still offered.
  const modelNames = models.length && !missing.includes('模型') ?
    new Map(models.map(model => [model.id, model.display_name])) : null;
  const analysis = trend?.analysis;
  const requestTitle = dimension === 'model' ? '模型调用分析' : '部门调用分析';
  const requestNote = totals && `已派发 ${metric(totals.dispatched_calls)} 次`;
  // Use window totals because covered idle buckets have zero cost even when all dispatches are unpriced.
  const unpricedOnly = totals && (totals.dispatched_calls ?? 0) > 0 && totals.cost_usd == null;
  const distributionMetric = selectedMetric ?? (unpricedOnly ? 'calls' : 'spend');
  const distributionNote = distributionMetric === 'spend'
    ? totals && `内部估算 ${formatUsageCost(totals.cost_usd, '—')} · ${pricingCoverage(totals.unpriced_calls)}`
    : unpricedOnly ? `暂无已计价金额，默认显示已派发请求数 · ${pricingCoverage(totals.unpriced_calls)}` : requestNote;
  // Assign colors by identifier order, independently of the request-count ranking.
  const observed = analysis?.series ?? [];
  const ranked = observed.slice(0, palette.length).sort((a, b) => a.id.localeCompare(b.id));
  const series = ranked.map((item, index) => ({...item,
    name: (dimension === 'model' ? usageModelName(item.id, modelNames) : undefined) ?? item.name,
    color: palette[index],
  }));
  // The server appends the combined remainder after six named series.
  series.push(...observed.slice(palette.length).map(item => ({...item, color: '#555d6b'})));
  function content(chartMetric: ChartMetric, mode: PlotMode | 'rank', title: string) {
    if (pending) return <LoadingHint className="workspace-panel-body" />;
    if (!analysis || !trend) return <div className="workspace-panel-body">
      <DataState kind={state.kind === 'forbidden' ? 'forbidden' : 'unavailable'} />
    </div>;
    if (!series.length && trend.coverage.status !== 'complete') return <div className="workspace-panel-body">
      <ReportEmpty result={trend} message="当前范围没有匹配数据" />
    </div>;
    if (mode === 'rank') return <RequestRanking series={series} dimension={dimension} />;
    return <UsagePlot key={`${dimension}-${chartMetric}`} title={title} rows={analysis.points}
      series={series} bucket={trend.bucket} mode={mode} chartMetric={chartMetric} />;
  }
  return <div className="usage-chart-group" aria-busy={pending}>
    <Segments label="图表统计维度" options={[["model", "按模型"], ["department", "按部门"]] as const}
      selected={dimension} onSelect={selectDimension} />
    <ChartPanel ref={spendPanel} minHeight={analysis ? undefined : panelHeights.spend} title="消耗分布" icon="chart"
      note={distributionNote}
      controls={<>
        <Segments label="消耗分布指标" options={distributionMetrics} selected={distributionMetric} onSelect={setSelectedMetric} />
        <Segments label="消耗分布图类型" options={distributionModes} selected={distributionMode} onSelect={setDistributionMode} />
      </>}>
      {content(distributionMetric, distributionMode, distributionMetric === 'calls' ? '已派发请求分布' : '消耗分布')}
    </ChartPanel>
    <ChartPanel ref={requestPanel} minHeight={analysis ? undefined : panelHeights.requests} title={requestTitle} icon="activity"
      note={requestNote}
      controls={<Segments label="调用分析视图" options={requestModes} selected={requestMode} onSelect={setRequestMode} />}>
      {content('calls', requestMode, requestTitle)}
    </ChartPanel>
  </div>;
}

function Segments<T extends string>({label, options, selected, onSelect}: {
  label: string; options: readonly (readonly [T, string])[]; selected: T; onSelect: (value: T) => void;
}) {
  return <div className="workspace-segment usage-chart-segment" role="group" aria-label={label}>
    {options.map(([value, text]) => <button key={value} type="button" aria-pressed={value === selected}
      onClick={() => onSelect(value)}>{text}</button>)}
  </div>;
}

function ChartPanel({ref, minHeight, title, icon, note, controls, children}: {
  ref: Ref<HTMLElement>; minHeight?: number;
  title: string; icon: 'chart' | 'activity'; note: ReactNode; controls: ReactNode; children: ReactNode;
}) {
  return <section ref={ref} className="workspace-panel usage-chart-panel" aria-label={title} style={{minHeight}}>
    <header className="workspace-panel-head">
      <div className="usage-chart-heading"><span className="v3-symbol"><Icon name={icon} size={16} /></span>
        <h2>{title}</h2>{note && <small>{note}</small>}</div>
      {controls}
    </header>
    {children}
  </section>;
}

function amount(value: UsageAnalysisValue | undefined, chartMetric: ChartMetric) {
  return chartMetric === 'spend'
    ? value?.cost_usd == null ? null : Number(value.cost_usd)
    : value?.dispatched_calls ?? null;
}

function cell(value: UsageAnalysisValue | undefined, chartMetric: ChartMetric) {
  if (chartMetric === 'calls') return value?.dispatched_calls == null ? '未知' : metric(value.dispatched_calls);
  const cost = formatUsageCost(value?.cost_usd, '—');
  return `${cost}（${pricingCoverage(value?.unpriced_calls)}）`;
}

function curve(points: Coordinate[]) {
  return points.map(({x, y}, index) => {
    if (index === 0) return `M${x},${y}`;
    const previous = points[index - 1];
    const middle = (x + previous.x) / 2;
    return `C${middle},${previous.y} ${middle},${y} ${x},${y}`;
  }).join(' ');
}

function UsagePlot({title, rows, series, bucket, mode, chartMetric}: {
  title: string; rows: UsageAnalysis['points']; series: Series[]; bucket: UsageTrend['bucket']; mode: PlotMode; chartMetric: ChartMetric;
}) {
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const [index, setIndex] = useState<number | null>(null);
  const [size, setSize] = useState({width: 0, height: 0});
  const plot = useRef<HTMLDivElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const caption = useId();
  const active = series.filter(({id}) => !hidden.has(id));
  const buckets = rows.map(row => ({time: row.time, values: new Map(row.values.map(item => [item.series_id, item]))}));
  const totals = buckets.map(row => active.map(({id}) => amount(row.values.get(id), chartMetric)));
  const plotted = chartMetric === 'spend'
    ? buckets.some(row => active.some(({id}) => {
      const value = row.values.get(id);
      return value?.cost_usd != null && (value.dispatched_calls ?? 0) > 0;
    }))
    : totals.some(row => row.some(value => value !== null));
  const max = Math.max(0, ...totals.map(row => {
    const known = row.map(value => value ?? 0);
    return mode === 'bar' ? known.reduce((sum, value) => sum + value, 0) : Math.max(0, ...known);
  }));
  const rawStep = max ? max / 4.45 : chartMetric === 'spend' ? 0.25 : 1;
  const order = 10 ** Math.floor(Math.log10(rawStep));
  const step = Math.max(chartMetric === 'calls' ? 1 : 0, ([1, 2, 2.5, 5, 10].find(n => n * order >= rawStep) ?? 10) * order);
  const intervals = Math.max(1, Math.ceil(max / step));
  const ticks = Array.from({length: intervals + 1}, (_, i) => {
    const value = i * step;
    return {value, label: value > 0 && value < 0.00001 ? value.toExponential(1) : compact.format(value)};
  });
  const {width, height} = size;
  const top = 19;
  const base = height - 31;
  const left = Math.max(29, 16 + 7 * Math.max(...ticks.map(({label}) => label.length)));
  const right = width - 8;
  const gap = (right - left) / Math.max(buckets.length, 1);
  const barWidth = Math.max(1, gap - Math.min(gap * .23, 9));
  const y = (value: number) => base - (base - top) * (value / (intervals * step));
  const x = (i: number) => left + gap * (i + .5);
  const tickEvery = Math.max(1, Math.ceil(buckets.length / Math.max(2, Math.floor((right - left) / 63))));
  const showPlot = width > left + 20 && plotted;
  const focused = index == null ? undefined : buckets[index];
  const iso = (time: string) => new Date(time).toISOString();

  useLayoutEffect(() => {
    if (!plot.current) return;
    const observer = new ResizeObserver(([entry]) => {
      setSize({width: entry.contentRect.width, height: entry.contentRect.height});
    });
    observer.observe(plot.current);
    return () => observer.disconnect();
  }, []);

  function hover(event: PointerEvent<HTMLDivElement>) {
    const at = event.clientX - event.currentTarget.getBoundingClientRect().left;
    setIndex(at < left || at > right ? null : Math.min(rows.length - 1, Math.floor((at - left) / gap)));
  }

  return <div className="workspace-panel-body usage-chart-body">
    <div className="usage-plot" ref={plot} role="group" aria-label={`${title}，使用左右方向键查看各时段`} tabIndex={showPlot ? 0 : undefined}
      onPointerMove={showPlot ? hover : undefined} onPointerDown={showPlot ? hover : undefined}
      onPointerLeave={() => setIndex(null)} onBlur={() => setIndex(null)} onKeyDown={event => {
        if (event.key === 'Escape') setIndex(null);
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const forward = event.key === 'ArrowRight';
        setIndex(value => value == null ? (forward ? 0 : rows.length - 1) : Math.min(rows.length - 1, Math.max(0, value + (forward ? 1 : -1))));
      }}>
      {showPlot && <svg viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
        <line className="usage-plot-baseline" x1={left} x2={right} y1={base} y2={base} />
        {ticks.map(tick => <text key={tick.value} className="usage-plot-axis" x={left - 12} y={y(tick.value)} textAnchor="end" dominantBaseline="middle">{tick.label}</text>)}
        {buckets.map(({time}, i) => i % tickEvery === 0 && <text key={time} className="usage-plot-axis"
          x={Math.max(left + 16, Math.min(right - 17, x(i)))} y={base + 22} textAnchor="middle">
          {bucket === 'hour' ? iso(time).slice(11, 16) : iso(time).slice(5, 10)}</text>)}
        {mode === 'bar' ? totals.map((values, i) => {
          let stack = 0;
          return values.map((value, j) => {
            if (value == null || value === 0) return null;
            const bottom = y(stack);
            stack += value;
            const start = y(stack);
            return <rect key={`${buckets[i].time}-${active[j].id}`} x={x(i) - barWidth / 2} y={start} width={barWidth} height={bottom - start} fill={active[j].color} />;
          });
        }) : active.map((entry, j) => {
          const segments: Coordinate[][] = [];
          totals.forEach((values, i) => {
            const value = values[j];
            if (value == null) return;
            if (i === 0 || totals[i - 1][j] == null) segments.push([]);
            segments.at(-1)?.push({x: x(i), y: y(value)});
          });
          return <g key={entry.id}>{segments.map(points => {
            const start = points[0];
            if (points.length === 1) return <circle key={start.x} cx={start.x} cy={start.y} r="2.5" fill={entry.color} />;
            const line = curve(points);
            return <g key={start.x}><path d={`${line} L${points.at(-1)?.x},${base} L${start.x},${base} Z`} fill={entry.color} fillOpacity=".065" />
              <path d={line} fill="none" stroke={entry.color} strokeWidth="1.6" /></g>;
          })}</g>;
        })}
        {index != null && focused && <g>
          <line className="usage-plot-cross" x1={x(index)} x2={x(index)} y1={top} y2={base} />
          {mode === 'area' && totals[index].map((value, j) => value == null ? null : <circle key={active[j].id}
            cx={x(index)} cy={y(value)} r="4" fill={active[j].color} className="usage-plot-point" />)}
        </g>}
      </svg>}
      {!plotted && <p className="usage-plot-empty">{series.length && !active.length ? '点击图例显示至少一个系列。' :
        chartMetric === 'spend' && series.length ? '当前可见系列暂无已计价金额。' : '当前范围没有匹配数据。'}</p>}
      {showPlot && index != null && focused && <div className="usage-plot-tooltip" role="status"
        style={x(index) > width / 2 ? {right: width - x(index) + 10} : {left: x(index) + 10}}>
        <strong>{iso(focused.time).slice(0, 16).replace('T', ' ')} UTC</strong>
        {active.map(entry => <div key={entry.id}><Swatch color={entry.color} />{entry.name}
          <b>{cell(focused.values.get(entry.id), chartMetric)}</b></div>)}
      </div>}
    </div>
    <div className="usage-chart-legend" role="group" aria-label={`${title}图例`}>
      {series.map(entry => <button key={entry.id} type="button" aria-pressed={!hidden.has(entry.id)} onClick={() => {
        setIndex(null);
        setHidden(previous => {
          const next = new Set(previous);
          if (!next.delete(entry.id)) next.add(entry.id);
          return next;
        });
      }}><Swatch color={entry.color} />{entry.name}</button>)}
    </div>
    <div className="usage-chart-data-row">
      {series.length > 0 && <button type="button" className="usage-chart-data" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>数据表</button>}
    </div>
    <dialog ref={dialog} className="workspace-dialog usage-chart-dialog" aria-labelledby={caption}>
      <header className="workspace-panel-head"><h2 id={caption}>{title}数据表</h2>
        <form method="dialog" className="workspace-panel-action"><button className="workspace-button">关闭</button></form></header>
      <div className="workspace-panel-body"><div className="admin-table-scroll" tabIndex={0} role="region" aria-label={`${title}分时数据`}>
        <table className="usage-table workspace-table"><thead><tr><th scope="col">时段起点（UTC）</th>
          {active.map(entry => <th key={entry.id} scope="col">{entry.name}</th>)}</tr></thead>
          <tbody>{buckets.map(row => <tr key={row.time}><th scope="row">{iso(row.time).slice(0, 16).replace('T', ' ')}</th>
            {active.map(entry => <td key={entry.id}>{cell(row.values.get(entry.id), chartMetric)}</td>)}</tr>)}</tbody>
        </table>
      </div></div>
    </dialog>
  </div>;
}

function Swatch({color}: {color: string}) {
  return <i className="usage-chart-swatch" aria-hidden="true" style={{backgroundColor: color}} />;
}

function RequestRanking({series, dimension}: {series: Series[]; dimension: UsageDimension}) {
  const ranked = [...series].sort((a, b) => b.dispatched_calls - a.dispatched_calls || a.name.localeCompare(b.name, 'zh-CN'));
  const total = series.reduce((sum, row) => sum + row.dispatched_calls, 0);
  return <div className="workspace-panel-body usage-chart-ranking">
    {total ? <div className="admin-table-scroll" tabIndex={0} role="region" aria-label="调用次数排行">
      <table className="usage-table workspace-table"><thead><tr><th scope="col">{dimension === 'model' ? '模型' : '部门'}</th>
        <th scope="col" aria-sort="descending">调用次数</th><th scope="col">占比</th></tr></thead>
        <tbody>{ranked.map(row => <tr key={row.id}><th scope="row">{row.name}</th><td>{metric(row.dispatched_calls)}</td>
          <td><span className="usage-chart-share" aria-hidden="true"><span style={{width: percent.format(row.dispatched_calls / total)}} /></span>
            {percent.format(row.dispatched_calls / total)}</td></tr>)}</tbody></table>
    </div> : <DataState kind="empty" title="当前范围没有匹配数据" />}
  </div>;
}
