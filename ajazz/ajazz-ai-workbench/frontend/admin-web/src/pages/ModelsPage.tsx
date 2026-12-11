import {useEffect, useRef, useState, type FormEvent} from 'react';
import {Icon} from '@ajazz/ui';
import {AdminError} from '../api/adminHttp';
import {createModelGroup, loadModelCatalog, loadModelGroups, type AccessKind, type ModelAccess, type ModelCatalog, type ModelGroup} from '../api/modelAccess';
import {DataState} from '../components/DataState';
import {V3Dialog, V3PanelHead, V3Table, V3Tabs} from '../features/AdminV3';
import {ModelAccessEditor} from '../features/ModelAccessEditor';
import {useModelAccessRows, type AccessRows} from '../features/useModelAccessRows';
import {loadAllEmployees, loadDepartments} from '../rosterApi';
import type {FeaturePageProps} from '../shell/page';
import './ModelsPage.css';

type Read<T> = {kind: 'loading' | 'unavailable' | 'forbidden'} | {kind: 'ready'; value: T};
type Target = {kind: AccessKind; id: string; detail?: boolean};
const tabs = [['employees', '员工分配'], ['departments', '部门分配'], ['groups', '模型组'], ['catalog', '模型目录']] as const;
const rowsPerPage = 10;
const matches = (value: string, query: string) => value.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());

function useRead<T>(load: (signal: AbortSignal) => Promise<T>, {expire, signal}: FeaturePageProps) {
  const [state, setState] = useState<Read<T>>({kind: 'loading'});
  const [attempt, setAttempt] = useState(0);
  const retry = () => {setState({kind: 'loading'}); setAttempt(count => count + 1);};
  useEffect(() => {
    const controller = new AbortController();
    const readSignal = AbortSignal.any([controller.signal, signal]);
    load(readSignal).then(value => {
      if (!readSignal.aborted) setState({kind: 'ready', value});
    }).catch(error => {
      if (readSignal.aborted) return;
      if (error instanceof AdminError && error.status === 401) expire();
      else setState({kind: error instanceof AdminError && error.status === 403 ? 'forbidden' : 'unavailable'});
    });
    return () => controller.abort();
  }, [attempt, expire, load, signal]);
  return {state, retry};
}

export function ModelsPage(props: FeaturePageProps) {
  const [tab, setTab] = useState<typeof tabs[number][0]>('employees');
  const [target, setTarget] = useState<Target | undefined>(() => props.employeeId ? {kind: 'employee', id: props.employeeId.toLowerCase()} : undefined);
  const [groupDialog, setGroupDialog] = useState<ModelGroup | 'new'>();
  const [building, setBuilding] = useState(false);
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);
  const [query, setQuery] = useState('');
  const [department, setDepartment] = useState('');
  const [group, setGroup] = useState('');
  const [page, setPage] = useState(1);
  const [catalogQuery, setCatalogQuery] = useState('');
  const employeeRead = useRead(loadAllEmployees, props);
  const departmentRead = useRead(loadDepartments, props);
  const catalogRead = useRead(loadModelCatalog, props);
  const groupRead = useRead(loadModelGroups, props);
  const employees = employeeRead.state.kind === 'ready' ? employeeRead.state.value : [];
  const departments = departmentRead.state.kind === 'ready' ? departmentRead.state.value : [];
  const catalog = catalogRead.state.kind === 'ready' ? catalogRead.state.value : undefined;
  const groups = groupRead.state.kind === 'ready' ? groupRead.state.value : [];
  const candidates = employees.filter(person => (!department || person.department_id === department) &&
    [person.name, person.department, person.id].some(value => matches(value, query)));
  const candidatePage = Math.min(page, Math.max(1, Math.ceil(candidates.length / rowsPerPage)));
  const employeeScope = tab === 'groups' && groups.length ? employees : tab !== 'employees' ? [] : group ? candidates :
    candidates.slice((candidatePage - 1) * rowsPerPage, candidatePage * rowsPerPage);
  const employeeAccess = useModelAccessRows('employee', employeeScope.map(person => person.id), revision, props);
  // Use the department recorded by the access view if the employee moved since roster read.
  const inheritedDepartments = employeeScope.map(person => employeeAccess.get(person.id)?.department_id ?? person.department_id);
  const departmentIds = tab === 'departments' || tab === 'groups' && groups.length ? departments.map(row => row.id) :
    [...new Set(inheritedDepartments)];
  const departmentAccess = useModelAccessRows('department', departmentIds, revision, props);
  const filtering = Boolean(group) && (employeeAccess.size < employeeScope.length || departmentAccess.size < departmentIds.length);
  const filterErrors = Boolean(group) && (!allReadable(employeeAccess, employeeScope.length) || !allReadable(departmentAccess, departmentIds.length));
  const matching = group ? candidates.filter(row => employeeAccess.get(row.id)?.model_group_id === group ||
    departmentAccess.get(employeeAccess.get(row.id)?.department_id ?? row.department_id)?.model_group_id === group) : candidates;
  const last = Math.max(1, Math.ceil(matching.length / rowsPerPage));
  const current = Math.min(page, last);
  const visible = matching.slice((current - 1) * rowsPerPage, current * rowsPerPage);
  const selectedName = (target?.kind === 'employee' ? employees : departments).find(row => row.id === target?.id)?.name;
  const groupLabel = (id: string | null | undefined) => groups.find(entry => entry.id === id)?.name ?? (id ? '名称未取得' : '—');
  const closeTarget = () => {setTarget(undefined); setRevision(value => value + 1);};
  function resetEmployee() {setQuery(''); setDepartment(''); setGroup(''); setPage(1);}
  const catalogRows = catalog?.items.filter(model => matches(model.id, catalogQuery) || matches(model.display_name, catalogQuery)) ?? [];

  return <div className="admin-v3 v3-view">
    <div className="v3-toolbar"><V3Tabs label="模型管理视图" items={tabs} value={tab} onChange={setTab} />
      <div className="v3-unit">{notice && <span className="v3-notice" role="status">{notice}</span>}
        <button type="button" className="v3-btn v3-btn-primary" disabled={!catalog?.writes_enabled || !catalog.items.length || groupRead.state.kind !== 'ready'}
          onClick={() => {setNotice(''); setGroupDialog('new');}}><Icon name="plus" size={14} />新建模型组</button>
      </div>
    </div>
    {tab === 'employees' && <section className="v3-view" aria-labelledby="models-employee-title">
      <form className="v3-card v3-filters" role="search" aria-label="筛选员工" onReset={resetEmployee} onSubmit={event => event.preventDefault()}>
        <label className="v3-search">员工 <input type="search" name="employeeSearch" className="v3-field" value={query}
          placeholder="搜索姓名或员工 ID" onChange={event => {setQuery(event.target.value); setPage(1);}} /></label>
        <label>部门 <select className="v3-field" value={department} onChange={event => {setDepartment(event.target.value); setPage(1);}}>
          <option value="">全体部门</option>{departments.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select></label>
        <label>模型组 <select className="v3-field" value={group} onChange={event => {setGroup(event.target.value); setPage(1);}}>
          <option value="">全部模型组</option>{groups.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select></label>
        <button type="reset" className="v3-btn">重置筛选</button>
      </form>
      <section className="v3-card">
        <V3PanelHead id="models-employee-title" title="员工列表" icon="users" note={employeeRead.state.kind === 'ready' &&
          !filtering ? `${filterErrors ? '已匹配' : '共'} ${matching.length} 人` : undefined} />
        {employeeRead.state.kind !== 'ready' ? <ListState state={employeeRead.state} title="无法加载员工名单" retry={employeeRead.retry} /> :
          <V3Table label="员工模型分配表" columns={['员工', '所属部门', '继承的模型组', '个人分配组', ['可调用模型', 'numeric'], ['操作', 'actions']]}
            empty={filtering ? '正在查找组内员工…' : !visible.length ? candidates.length && !filterErrors ? '没有匹配的员工' :
              filterErrors ? '未读取到匹配员工，部分授权暂不可用。' : employees.length ? '没有匹配的员工' : '暂无员工' : undefined}>
            {visible.map(person => {
              const mine = employeeAccess.get(person.id);
              const dept = departmentAccess.get(mine?.department_id ?? person.department_id);
              const name = person.name;
              return <tr key={person.id} data-employee-id={person.id}>
                <th scope="row" title={person.id}>{name}<small className="v3-secondary">{person.id.slice(-8)}</small></th>
                <td>{departments.find(row => row.id === mine?.department_id)?.name ?? person.department}</td>
                <td>{dept?.model_group_id ? <span className="v3-chip v3-inherited">{groupLabel(dept.model_group_id)}</span> : '—'}</td>
                <td>{mine?.model_group_id ? <span className="v3-chip v3-direct">{groupLabel(mine.model_group_id)}</span> : '—'}</td>
                <td className="v3-model-count v3-numeric">{mine?.effective_model_ids.length ?? '—'}</td>
                <td className="v3-actions"><button type="button" className="v3-btn" aria-label={`配置 ${name}`}
                  onClick={() => setTarget({kind: 'employee', id: person.id})}>分配</button>{' '}
                  <button type="button" className="v3-btn" onClick={() => setTarget({kind: 'employee', id: person.id, detail: true})}>查看权限</button></td>
              </tr>;
            })}
          </V3Table>}
        {!filtering && last > 1 && <div className="v3-panel-content v3-dialog-actions" aria-label="模型授权员工分页">
          <button className="v3-btn" type="button" disabled={current === 1} onClick={() => setPage(current - 1)}>上一页</button>
          <span>第 {current} / {last} 页</span>
          <button className="v3-btn" type="button" disabled={current === last} onClick={() => setPage(current + 1)}>下一页</button>
        </div>}
      </section>
      <p className="v3-terms">个人分配受当前部门权限上限约束。{!filtering && filterErrors ? '部分授权未能读取，筛选结果可能不完整。' : ''}</p>
    </section>}
    {tab === 'departments' && <section className="v3-view" aria-labelledby="models-department-title">
      <section className="v3-card"><V3PanelHead id="models-department-title" title="部门列表" icon="network" steel
        note={departmentRead.state.kind === 'ready' ? `共 ${departments.length} 个` : undefined} />
        {departmentRead.state.kind !== 'ready' ? <ListState state={departmentRead.state} title="无法加载部门名单" retry={departmentRead.retry} /> :
          <V3Table label="部门模型分配表" columns={['部门', ['员工数', 'numeric'], '已分配模型组', ['部门模型数', 'numeric'], ['操作', 'actions']]}
            empty={!departments.length ? '暂无部门' : undefined}>
            {departments.map(row => {
              const access = departmentAccess.get(row.id);
              return <tr key={row.id} data-department-id={row.id}><th scope="row">{row.name}</th>
                <td className="v3-numeric">{employeeRead.state.kind === 'ready' ? employees.filter(person => person.department_id === row.id).length : '—'}</td>
                <td>{access?.model_group_id ? <span className="v3-chip v3-inherited">{groupLabel(access.model_group_id)}</span> : '—'}</td>
                <td className="v3-model-count v3-numeric">{access?.effective_model_ids.length ?? '—'}</td>
                <td className="v3-actions"><button className="v3-btn" type="button" onClick={() => setTarget({kind: 'department', id: row.id})}>分配</button>{' '}
                  <button className="v3-btn" type="button" onClick={() => {resetEmployee(); setDepartment(row.id); setTab('employees');}}>查看员工</button></td></tr>;
            })}
          </V3Table>}
      </section>
      <p className="v3-terms">保存部门分配后，该组会成为部门内员工可用模型的上限。</p>
    </section>}
    {tab === 'groups' && <section className="v3-view" aria-labelledby="models-group-title">
      <section className="v3-card"><V3PanelHead id="models-group-title" title="模型组列表" icon="grid"
        note={groupRead.state.kind === 'ready' ? `共 ${groups.length} 个` : undefined} />
        {groupRead.state.kind !== 'ready' ? <ListState state={groupRead.state} title="暂时无法读取模型分组" retry={groupRead.retry} /> :
          <V3Table label="模型分组表格" columns={['模型组', '用途', ['组内模型', 'numeric'], ['已分配部门', 'numeric'], ['直接分配员工', 'numeric'], ['操作', 'actions']]}
            empty={!groups.length ? '暂无模型分组' : undefined}>
            {groups.map(row => <tr key={row.id}><th scope="row">{row.name}</th><td>—</td>
              <td className="v3-model-count v3-numeric">{row.model_ids.length}</td>
              <td className="v3-numeric">{departmentRead.state.kind === 'ready' ? countBindings(departmentAccess, departments.length, row.id) : '—'}</td>
              <td className="v3-numeric">{employeeRead.state.kind === 'ready' ? countBindings(employeeAccess, employees.length, row.id) : '—'}</td>
              <td className="v3-actions"><button type="button" className="v3-btn" onClick={() => setGroupDialog(row)}>查看模型组</button></td></tr>)}
          </V3Table>}
      </section>
      <p className="v3-terms">已保存的模型组不可编辑。调整组内模型时，新建模型组后重新分配。</p>
    </section>}
    {tab === 'catalog' && <section className="v3-view" aria-labelledby="models-catalog-title">
      <form className="v3-card v3-filters" role="search" aria-label="筛选模型" onSubmit={event => event.preventDefault()} onReset={() => setCatalogQuery('')}>
        <label className="v3-search">模型 <input type="search" className="v3-field" placeholder="搜索模型 ID" value={catalogQuery}
          onChange={event => setCatalogQuery(event.target.value)} /></label>
        <label>提供商 <select className="v3-field" disabled><option>未返回提供商</option></select></label>
        <button type="reset" className="v3-btn">重置筛选</button>
      </form>
      <section className="v3-card"><V3PanelHead id="models-catalog-title" title="模型列表" icon="grid" steel
        note={catalog ? `共 ${catalogRows.length} 个` : undefined} />
        {!catalog && catalogRead.state.kind !== 'ready' ? <ListState state={catalogRead.state} title="模型目录暂不可用" retry={catalogRead.retry} /> :
          <V3Table label="模型目录表格" columns={['模型 ID', '提供商', '所属模型组']}
            empty={!catalogRows.length ? catalog?.items.length ? '没有匹配的模型' : '目录中没有可分配的模型' : undefined}>
            {catalogRows.map(model => <tr key={model.id}><th scope="row"><code>{model.id}</code><small className="v3-secondary">{model.display_name}</small></th>
              <td>—</td><td><div className="v3-chips">{groups.some(row => row.model_ids.includes(model.id)) ?
                groups.filter(row => row.model_ids.includes(model.id)).map(row => <span className="v3-chip" key={row.id}>{row.name}</span>) : '—'}</div></td></tr>)}
          </V3Table>}
      </section>{catalog && !catalog.writes_enabled && <p className="v3-terms" role="status">模型授权当前为只读。服务器尚未开放写入。</p>}
    </section>}
    {target && <V3Dialog onClose={closeTarget} title={target.detail ? `${selectedName ?? '员工'} · 模型权限` :
      `分配模型组${selectedName ? ` · ${selectedName}` : ''}`}>
      {target.detail ? <AccessDetails access={employeeAccess.get(target.id)} inherited={departmentAccess.get(employeeAccess.get(target.id)?.department_id ?? '')}
        groupLabel={groupLabel} /> : <ModelAccessEditor {...target} name={selectedName} groups={groups} csrf={props.csrf} expire={props.expire} signal={props.signal} />}
    </V3Dialog>}
    {groupDialog && <V3Dialog title={groupDialog === 'new' ? '新建模型组' : `模型组 · ${groupDialog.name}`}
      busy={building} onClose={() => setGroupDialog(undefined)}>
      {groupDialog === 'new' && catalog ? <NewGroup catalog={catalog} onBusy={setBuilding} props={props} onComplete={created => {
        setGroupDialog(undefined); setTab('groups'); setNotice(`已创建分组「${created.name}」。`); groupRead.retry();
      }} onCancel={() => setGroupDialog(undefined)} /> : groupDialog !== 'new' &&
        <V3Table label="组内模型" columns={['模型 ID']} empty={!groupDialog.model_ids.length ? '暂无模型' : undefined}>
          {groupDialog.model_ids.map(id => <tr key={id}><td><code>{id}</code></td></tr>)}
        </V3Table>}
    </V3Dialog>}
  </div>;
}

function allReadable(rows: AccessRows, expected: number) {
  return rows.size === expected && [...rows.values()].every(value => value !== null);
}

function countBindings(rows: AccessRows, expected: number, id: string) {
  return allReadable(rows, expected) ? [...rows.values()].filter(value => value?.model_group_id === id).length : '—';
}

function ListState({state, title, retry}: {state: Exclude<Read<never>, {kind: 'ready'}>; title: string; retry: () => void}) {
  return <div className="v3-panel-content"><DataState kind={state.kind} title={state.kind === 'unavailable' ? title : undefined}
    retry={state.kind === 'unavailable' ? retry : undefined} /></div>;
}

function AccessDetails({access, inherited, groupLabel}: {access?: ModelAccess | null; inherited?: ModelAccess | null;
  groupLabel: (id: string | null | undefined) => string}) {
  return <div className="v3-view"><div><small>继承的模型组</small><div>{groupLabel(inherited?.model_group_id)}</div></div>
    <div><small>个人分配组</small><div>{groupLabel(access?.model_group_id)}</div></div>
    <h2>可调用模型{access ? `（${access.effective_model_ids.length}）` : ''}</h2>
    <section className="v3-card"><V3Table label="可调用模型及授权来源" columns={['模型 ID', '授权来源']}
      empty={access === undefined ? '正在读取授权…' : !access ? '授权暂不可用' : !access.effective_model_ids.length ? '当前没有可调用模型。' : undefined}>
      {access?.effective_model_ids.map(id => <tr key={id}><td><code>{id}</code></td>
        <td>{access.kind === 'employee' && access.mode === 'default' ? '默认策略 · 部门上限' : '个人分配 · 部门上限'}</td></tr>)}
    </V3Table></section>
  </div>;
}

function NewGroup({catalog, props, onBusy, onComplete, onCancel}: {catalog: ModelCatalog; props: FeaturePageProps;
  onBusy: (busy: boolean) => void; onComplete: (group: ModelGroup) => void; onCancel: () => void}) {
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [count, setCount] = useState(0);
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || props.signal.aborted || !catalog.writes_enabled) return;
    const form = new FormData(event.currentTarget);
    const name = String(form.get('groupName') ?? '').trim();
    const ids = form.getAll('groupModelId').map(String);
    if (!name || !ids.length || ids.length > 256) {setError('请输入模型组名称，并选择 1 至 256 个模型。'); return;}
    pending.current = true;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      const result = await createModelGroup(name, ids, props.csrf, props.signal);
      if (!props.signal.aborted) onComplete(result);
    } catch (failure) {
      if (props.signal.aborted) return;
      const status = failure instanceof AdminError ? failure.status : undefined;
      if (status === 401) props.expire();
      else setError(status === 409 ? '已存在同名分组，请更换名称。' : status === 422 ? '分组未保存，请核对名称和模型目录。' : '创建未确认，请核对模型组列表。');
    } finally {
      pending.current = false;
      if (!props.signal.aborted) {onBusy(false); setBusy(false);}
    }
  }
  return <form className="v3-form" aria-label="新建模型分组" onSubmit={save}>
    <div className="v3-form-fields"><label>模型组名称<input className="v3-field" name="groupName" required maxLength={80} disabled={busy} placeholder="例如 C 组" /></label>
      <label>用途<input className="v3-field" disabled placeholder="服务端暂不存储用途" /></label></div>
    <fieldset disabled={busy}><legend>选择组内模型</legend>
      <div className="v3-toolbar"><input className="v3-field" type="search" aria-label="搜索组内模型" placeholder="搜索模型 ID" value={search}
        onChange={event => setSearch(event.target.value)} /><small aria-live="polite">已选 {count} / {catalog.items.length} 个</small></div>
      <div className="v3-choices">{catalog.items.map(model => <label key={model.id} className="v3-choice" hidden={!matches(model.id, search) && !matches(model.display_name, search)}>
        <input type="checkbox" name="groupModelId" value={model.id} onChange={event => {
          const delta = event.target.checked ? 1 : -1; setCount(old => old + delta);
        }} /><span><code>{model.id}</code><small className="v3-secondary">{model.display_name}</small></span></label>)}</div>
    </fieldset>
    {error && <p className="v3-warning" role="alert">{error}</p>}
    <div className="v3-dialog-actions"><button type="button" className="v3-btn" disabled={busy} onClick={onCancel}>取消</button>
      <button className="v3-btn v3-btn-primary" disabled={busy}>保存模型组</button></div>
  </form>;
}
