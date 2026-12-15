import { createContext, useContext, useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { AdminError } from '../api/adminHttp';
import { loadModelCatalog, type CatalogModel } from '../api/modelAccess';
import { departmentLabels, loadAllEmployees, loadDepartments, type Department, type Employee } from '../rosterApi';
import { customWindow, presetWindow, type ReportPeriod, type UsageFilter } from './usageFilters';
import './workspace.css';

const periods = [
  ['today', '今天'], ['7d', '近 7 天'], ['30d', '近 30 天'], ['custom', '自选日期'],
] as const;
type WindowSelection = Pick<UsageFilter, 'period' | 'from' | 'to'>;

export function PeriodControl({ period, from, to, onSelect }: WindowSelection & {
  onSelect: (window: WindowSelection) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState(false);
  const formId = useId();
  const form = useRef<HTMLFormElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!editing) return;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !trigger.current?.contains(event.target) && !form.current?.contains(event.target)) setEditing(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (event.target instanceof Node && (form.current?.contains(event.target) || trigger.current?.contains(event.target))) {
        event.preventDefault();
        trigger.current?.focus({preventScroll: true});
      }
      setEditing(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [editing]);
  const today = new Date().toISOString().slice(0, 10);
  const firstDay = from && Number.isFinite(Date.parse(from)) ? new Date(from).toISOString().slice(0, 10) : today;
  const lastDay = to && Number.isFinite(Date.parse(to)) ? new Date(Date.parse(to) - 1).toISOString().slice(0, 10) : today;
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const window = customWindow(String(fields.get('dateFrom')), String(fields.get('dateThrough')));
    if (!window) { setError(true); return; }
    setEditing(false);
    trigger.current?.focus({preventScroll: true});
    onSelect(window);
  }
  return <>
    <div className="workspace-segment" role="group" aria-label="时间范围">
      {periods.map(([id, label]) => <button key={id} type="button" aria-pressed={period === id}
        ref={id === 'custom' ? trigger : undefined} aria-expanded={id === 'custom' ? editing : undefined}
        aria-controls={id === 'custom' && editing ? formId : undefined} onClick={() => {
          if (id === 'custom') {
            if (!editing) { setEditing(true); setError(false); }
          } else if (period !== id) {
            setEditing(false);
            onSelect(presetWindow(id));
          } else {
            setEditing(false);
          }
        }}>{label}</button>)}
    </div>
    {editing && <form id={formId} ref={form} className="workspace-dates" aria-label="自选日期" onSubmit={apply}>
      <label>开始日期（UTC）<input name="dateFrom" type="date" defaultValue={firstDay} max={today} required /></label>
      <label>结束日期（UTC）<input name="dateThrough" type="date" defaultValue={lastDay} max={today} required /></label>
      <button type="submit" className="workspace-button">应用日期</button>
      {error && <span role="alert">请选择最近 30 天内有效的起止日期。</span>}
    </form>}
  </>;
}

type Lookups = { departments: Department[]; employees: Employee[]; models: CatalogModel[]; missing: string[] };
const empty: Lookups = {departments: [], employees: [], models: [], missing: []};
const LookupsContext = createContext(empty);

export function WorkspaceLookups({ children, signal, expire }: {
  children: ReactNode; signal: AbortSignal; expire: () => void;
}) {
  const [lookups, setLookups] = useState(empty);
  useEffect(() => {
    const controller = new AbortController();
    const active = AbortSignal.any([signal, controller.signal]);
    const missing: string[] = [];
    const safe = <T,>(label: string, result: Promise<T[]>): Promise<T[]> => result.catch(error => {
      if (!active.aborted && error instanceof AdminError && error.status === 401) expire();
      missing.push(label);
      return [];
    });
    Promise.all([
      safe('部门', loadDepartments(active)),
      safe('员工', loadAllEmployees(active)),
      safe('模型', loadModelCatalog(active).then(catalog => catalog.items)),
    ]).then(([departments, employees, models]) => {
      if (!active.aborted) setLookups({departments, employees, models, missing});
    });
    return () => controller.abort();
  }, [signal, expire]);
  return <LookupsContext.Provider value={lookups}>{children}</LookupsContext.Provider>;
}

export const useWorkspaceLookups = () => useContext(LookupsContext);

export function WorkspaceFilters({ filter, onChange, onReset }: {
  filter: UsageFilter; onChange: (filter: UsageFilter) => void; onReset?: () => void;
}) {
  const {departments, employees, models, missing} = useWorkspaceLookups();
  const choices = [
    {key: 'modelId', label: '模型', all: '全部模型', options: models.map(row => ({id: row.id, name: row.display_name})), labels: undefined},
    {key: 'departmentId', label: '部门', all: '全体部门', options: departments, labels: departmentLabels(departments)},
    {key: 'employeeId', label: '员工', all: '全体员工', options: employees, labels: departmentLabels(employees)},
  ] as const;
  // Native selects can clip the distinguishing end of an ID even on desktop.
  const identitySlots = choices.flatMap(({key, label, labels, options}) => {
    if (!labels || !options.some(option => labels.get(option.id) !== option.name)) return [];
    const selected = options.find(option => option.id === filter[key]);
    return [{key, text: selected && labels.get(selected.id) !== selected.name ? `${label} ID ${selected.id}` : ''}];
  });
  const hasIdentity = identitySlots.some(slot => slot.text);
  const change = (next: Partial<UsageFilter>) => onChange({...filter, ...next, page: 1});
  return <section className="workspace-panel workspace-filters" aria-label="用量查询筛选">
    <PeriodControl period={filter.period ?? (filter.from ? 'custom' : '30d')}
      from={filter.from} to={filter.to} onSelect={change} />
    {choices.map(({key, label, all, options, labels}) => {
      const value = filter[key] ?? '';
      return <label key={key} className="workspace-select">{label}
        <select name={key} value={value} onChange={event => {
          const next = event.target.value || undefined;
          change({[key]: next});
        }}>
          <option value="">{all}</option>
          {value && !options.some(option => option.id === value) &&
            <option value={value} hidden>{value}</option>}
          {options.map(option => <option key={option.id} value={option.id}>{labels?.get(option.id) ?? option.name}</option>)}
        </select>
      </label>;
    })}
    <button className="workspace-button" type="button" onClick={onReset ?? (() =>
      change({modelId: undefined, departmentId: undefined, employeeId: undefined}))}>重置筛选</button>
    {!!identitySlots.length && <div className="workspace-filter-note workspace-filter-identities" role={hasIdentity ? 'status' : undefined}>
      {identitySlots.map(({key, text}) => <span key={key}>{text}</span>)}
    </div>}
    {!!missing.length && <span className="workspace-filter-note" role="status">{missing.join('、')}选项暂不可用。</span>}
  </section>;
}

export function Metrics({ items }: { items: {label: string; value: ReactNode; note?: ReactNode}[] }) {
  return <dl className="workspace-metrics" aria-label="核心指标">
    {items.map(({label, value, note}) => <div key={label}>
      <dt>{label}</dt><dd>{value}</dd>{note && <dd className="workspace-metric-note">{note}</dd>}
    </div>)}
  </dl>;
}
