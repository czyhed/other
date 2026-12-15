import type {MaskingFilters, MaskingSummary} from '../api/gatewayMasking';
import {metricValue} from '../features/TelemetryReading';
import './masking-flow.css';

type Side = 'agent' | 'provider';
type FlowProps = {
  agents: MaskingSummary['agents'];
  providers: MaskingSummary['providers'];
  filters: MaskingFilters;
  onFilter: (name: Side, value: string) => void;
  expanded: boolean;
  onExpand: (expanded: boolean) => void;
};
type Row = MaskingSummary['agents'][number] & {more?: number};

function visibleRows(rows: Row[], selected?: string): Row[] {
  if (rows.length <= 3) return rows;
  const shown = rows.slice(0, 3);
  const rest = rows.slice(3);
  const index = selected ? rest.findIndex(row => row.name === selected) : -1;
  if (index >= 0) [shown[2], rest[index]] = [rest[index], shown[2]];
  return [...shown, {name: '', more: rest.length, n: rest.reduce((sum, row) => sum + row.n, 0)}];
}

// Each bundle ends at the gateway. The summary has no client-to-provider pairs.
function Bundle({rows, out, height, max}: {rows: Row[]; out: boolean; height: number; max: number}) {
  const strands = rows.map(row => row.n ? Math.max(1, Math.round(18 * row.n / max)) : 0);
  const total = strands.reduce((sum, count) => sum + count, 0);
  let offset = 0;
  return <g className={out ? 'mask-flow-out' : 'mask-flow-in'}>
    {rows.map((row, i) => {
      const y = height / 2 + (i - (rows.length - 1) / 2) * 34;
      const count = strands[i];
      const start = offset;
      offset += count;
      return <g key={row.more ? 'more' : `row-${row.name}`}>
        {Array.from({length: count}, (_, j) => {
          const hub = total === 1 ? height / 2 : height * (.22 + .56 * (start + j) / (total - 1));
          const edge = y + (j - (count - 1) / 2) * 1.4;
          const d = out ? `M100 ${hub} C150 ${hub} 150 ${edge} 200 ${edge}` : `M0 ${edge} C50 ${edge} 50 ${hub} 100 ${hub}`;
          return <g key={j}>
            <path className="mask-flow-strand" d={d} pathLength={1} strokeOpacity={count === 1 ? .7 : out ? .43 : .22} />
            {j === Math.floor(count / 2) && <path className="mask-flow-dot" d={d} pathLength={1} />}
          </g>;
        })}
      </g>;
    })}
  </g>;
}

export function MaskingFlow({agents, providers, filters, onFilter, expanded, onExpand}: FlowProps) {
  const from = visibleRows(agents, filters.agent);
  const to = visibleRows(providers, filters.provider);
  const height = Math.max(from.length, to.length, 3) * 34;
  const max = Math.max(1, ...from.map(row => row.n), ...to.map(row => row.n));

  function nodes(side: Side, rows: Row[]) {
    const title = side === 'agent' ? '客户端' : '提供商';
    return <div className="mask-flow-nodes" role="group" aria-label={title}>
      <h4>{title}</h4>
      {!rows.length && <p>暂无命中</p>}
      {rows.map(({name, n, more}) => {
        const label = more ? `另 ${more} 项` : name || '未标记';
        const pressed = !!name && filters[side] === name;
        const count = metricValue(n);
        return <button type="button" key={more ? 'more' : `row-${name}`} disabled={!name}
          aria-pressed={name ? pressed : undefined} title={`${label} · ${count} 次`}
          onClick={() => onFilter(side, pressed ? '' : name)}>
          <span>{label}</span><small>{count}</small>
        </button>;
      })}
    </div>;
  }

  return <section className="mask-flow" aria-labelledby="mask-flow-title">
    <header><h3 id="mask-flow-title">脱敏路径</h3><small>客户端与提供商各自汇总</small></header>
    <div className="mask-flow-map" aria-label="客户端经 Magpie 路由至提供商" role="group">
      {nodes('agent', from)}
      <div className="mask-flow-center" style={{height}}>
        <svg aria-hidden="true" viewBox={`0 0 200 ${height}`} preserveAspectRatio="none">
          <Bundle rows={from} out={false} height={height} max={max} />
          <Bundle rows={to} out height={height} max={max} />
        </svg>
        <span>Magpie</span>
      </div>
      {nodes('provider', to)}
    </div>
    {(agents.length > 3 || providers.length > 3) && <details className="mask-flow-counts" open={expanded}
      onToggle={event => onExpand(event.currentTarget.open)}>
      <summary>查看全部流向计数</summary>
      <div>{nodes('agent', agents)}{nodes('provider', providers)}</div>
    </details>}
  </section>;
}
