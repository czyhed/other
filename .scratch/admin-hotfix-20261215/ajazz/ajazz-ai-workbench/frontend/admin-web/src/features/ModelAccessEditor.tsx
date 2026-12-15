import { useCallback, useEffect, useRef, useState } from 'react';
import { AdminError } from '../api/adminHttp';
import { inactiveReasons, loadModelAccess, loadModelCatalog, saveModelAccess,
  assignedGroupName, type AccessKind, type ModelAccess, type ModelAccessDraft, type ModelCatalog, type ModelGroup } from '../api/modelAccess';
import { DataState } from '../components/DataState';
import type { FeaturePageProps } from '../shell/page';

type Props = Pick<FeaturePageProps, 'csrf' | 'expire' | 'signal'> & {
  kind: AccessKind; id: string; name?: string; groups: ModelGroup[]; onBusy: (busy: boolean) => void;
};
type Catalog = ModelCatalog | 'forbidden' | 'unavailable';
type Load = {kind: 'loading' | 'forbidden' | 'unavailable' | 'missing'} |
  {kind: 'ready'; access: ModelAccess; catalog: Catalog; generation: number};
type Outcome = {kind: 'saved'; committed: ModelAccess} | {kind: 'conflict' | 'rejected' | 'uncertain'};

const sameModels = (a: string[] | null, b: string[] | null) =>
  a === null || b === null ? a === b : a.length === b.length && a.every(id => b.includes(id));

function outcomeMessage(outcome: Outcome, state: Load) {
  const current = state.kind === 'ready' ? state.access : null;
  switch (outcome.kind) {
    case 'conflict':
      if (current) return '授权修订或所属部门已变更。已回读服务器，请重新选择后再保存。';
      return state.kind === 'loading' ? '授权修订或所属部门已变更。正在确认服务器上的授权，请在回读后重新选择。' :
        '授权修订或所属部门已变更。回读尚未确认，请先重新加载授权。';
    case 'rejected': return '服务器拒绝了本次修改。请核对模型目录、部门上限和部门规则。';
    case 'uncertain': return '提交结果未确认。请核对服务器回读的授权后，再决定是否修改。';
    case 'saved':
      if (!current) return '服务器已接收提交，当前授权尚待回读确认。';
      return current.revision === outcome.committed.revision && current.department_id === outcome.committed.department_id &&
        current.model_group_id === outcome.committed.model_group_id &&
        sameModels(current.configured_model_ids, outcome.committed.configured_model_ids) ? '已保存并回读服务器授权。' :
        '提交后服务器授权已变更。已显示当前授权，请重新核对。';
  }
}

function ModelIds({title, ids, empty = '无'}: {title: string; ids: string[] | null; empty?: string}) {
  return <section aria-label={title}>
    <h3>{title}</h3>
    {ids?.length ? <ul>{ids.map(id => <li key={id}><code>{id}</code></li>)}</ul> : <p>{empty}</p>}
  </section>;
}

export function ModelAccessEditor({kind, id, name, groups, csrf, signal, expire, onBusy}: Props) {
  const [state, setState] = useState<Load>({kind: 'loading'});
  const [outcome, setOutcome] = useState<Outcome>();
  const scope = useRef<AbortSignal>(null);
  const pending = useRef(false);
  const generation = useRef(0);

  const activeRead = useRef<AbortController>(null);
  const read = useCallback(async (editorSignal: AbortSignal) => {
    activeRead.current?.abort();
    const controller = new AbortController();
    activeRead.current = controller;
    const readSignal = AbortSignal.any([editorSignal, controller.signal]);
    setState({kind: 'loading'});
    try {
      const [access, catalog] = await Promise.all([
        loadModelAccess(kind, id, readSignal),
        loadModelCatalog(readSignal).catch((error): Catalog => {
          if (error instanceof AdminError && error.status === 401) throw error;
          return error instanceof AdminError && error.status === 403 ? 'forbidden' : 'unavailable';
        }),
      ]);
      if (!readSignal.aborted) setState({kind: 'ready', access, catalog, generation: ++generation.current});
    } catch (error) {
      if (readSignal.aborted) return;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) expire();
      else setState({kind: status === 403 ? 'forbidden' : [404, 422].includes(status) ? 'missing' : 'unavailable'});
    } finally {
      controller.abort();
    }
  }, [expire, id, kind]);

  useEffect(() => {
    const controller = new AbortController();
    scope.current = AbortSignal.any([signal, controller.signal]);
    void read(scope.current);
    return () => controller.abort();
  }, [read, signal]);

  const reload = () => { if (scope.current && !scope.current.aborted) void read(scope.current); };

  async function save(access: ModelAccess, draft: ModelAccessDraft) {
    const writeSignal = scope.current;
    if (!writeSignal || writeSignal.aborted || pending.current) return;
    pending.current = true;
    onBusy(true);
    try {
      await saveAndRead(access, draft, writeSignal);
    } finally {
      pending.current = false;
      onBusy(false);
    }
  }

  async function saveAndRead(access: ModelAccess, draft: ModelAccessDraft, writeSignal: AbortSignal) {
    setOutcome(undefined);
    try {
      const committed = await saveModelAccess(access, draft, csrf, writeSignal);
      if (!writeSignal.aborted) setOutcome({kind: 'saved', committed});
    } catch (error) {
      if (writeSignal.aborted) return;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) { expire(); return; }
      if (status === 403) { setState({kind: 'forbidden'}); return; }
      setOutcome({kind: status === 409 ? 'conflict' : status === 422 ? 'rejected' : 'uncertain'});
    }
    if (!writeSignal.aborted) await read(writeSignal);
  }

  return <>
    {outcome && <p className="model-access-notice" role={outcome.kind === 'saved' ? 'status' : 'alert'}>
      {outcomeMessage(outcome, state)}
    </p>}
    {state.kind === 'missing' ? <DataState kind="empty" title="找不到所选授权对象" message="请选择名册中的员工或部门。" /> :
      state.kind !== 'ready' ? <DataState kind={state.kind}
        title={state.kind === 'unavailable' ? '模型授权暂不可用' : undefined}
        retry={state.kind === 'loading' ? undefined : reload} /> :
      <AccessPanel key={state.generation} access={state.access} catalog={state.catalog} name={name} groups={groups}
        reload={reload} submit={draft => void save(state.access, draft)} />}
  </>;
}

function AccessPanel({access, catalog, name, groups, reload, submit}: {
  access: ModelAccess; catalog: Catalog; name?: string; groups: ModelGroup[];
  reload: () => void; submit: (draft: ModelAccessDraft) => void;
}) {
  const employee = access.kind === 'employee';
  const restoring = employee && access.requires_explicit_restore;
  const source = restoring ? '授权缺失，待重新配置' : access.model_group_id ? `模型分组 · ${assignedGroupName(groups, access) ?? access.model_group_id}` :
    access.kind === 'department' ? '部门上限' : access.mode === 'default' ? '使用企业默认' :
    access.configured_model_ids.length ? '个人自定义' : '个人无模型';
  return <section className="workspace-panel" aria-labelledby="model-access-title">
    <header className="workspace-panel-head"><h2 id="model-access-title">{employee ? '员工授权详情' : '部门授权详情'}</h2>
      {name && <small>{name}</small>}
    </header>
    <div className="workspace-panel-body">
    <dl className="model-access-meta">
      {employee && <div><dt>员工标识</dt><dd><code>{access.employee_id}</code></dd></div>}
      <div><dt>当前部门标识</dt><dd><code>{access.department_id}</code></dd></div>
      <div><dt>授权修订</dt><dd>{access.revision}</dd></div>
      <div><dt>授权来源</dt><dd>{source}</dd></div>
    </dl>
    <div className="model-access-summary">
      <ModelIds title="已保存配置" ids={access.configured_model_ids}
        empty={restoring ? '首次登录授权缺失，未继承企业默认。' : access.configured_model_ids === null ? '继承企业默认模型授权' : undefined} />
      <ModelIds title="实际生效模型" ids={access.effective_model_ids} />
      {employee && <>
        <ModelIds title="企业默认名单" ids={access.enterprise_default_model_ids} />
        <ModelIds title="当前部门上限" ids={access.department_model_ids} />
      </>}
    </div>
    {access.inactive_models.length > 0 && <section aria-label="未生效模型" className="model-access-inactive">
      <h3>未生效模型</h3>
      <ul>{access.inactive_models.map(({model_id, reason}) => <li key={model_id}>
        <code>{model_id}</code> · {inactiveReasons[reason]}
      </li>)}</ul>
    </section>}
    <div className="model-access-change">
      {typeof catalog === 'string' ? <DataState kind={catalog}
        title={catalog === 'unavailable' ? '模型目录暂不可用' : undefined}
        message="目录确认后可编辑模型授权。" retry={reload} /> :
        catalog.writes_enabled ? <AccessForm access={access} catalog={catalog} groups={groups} submit={submit} /> :
          <p role="status">模型授权当前为只读。服务器尚未开放写入。</p>}
    </div>
    </div>
  </section>;
}

function AccessForm({access, catalog, groups, submit}: {
  access: ModelAccess; catalog: ModelCatalog; groups: ModelGroup[]; submit: (draft: ModelAccessDraft) => void;
}) {
  const restoring = access.kind === 'employee' && access.requires_explicit_restore;
  const [mode, setMode] = useState<'group' | 'default' | 'custom' | null>(restoring ? null :
    access.model_group_id ? 'group' : access.configured_model_ids === null ? 'default' : 'custom');
  const [groupId, setGroupId] = useState(access.model_group_id ?? '');
  const [selected, setSelected] = useState(access.configured_model_ids ?? []);
  const [saving, setSaving] = useState(false);
  const employee = access.kind === 'employee';
  const ceiling = !employee ? null : mode === 'group' ? access.group_department_model_ids : access.custom_department_model_ids;
  const eligible = catalog.items.filter(model => !ceiling || ceiling.includes(model.id));
  const eligibleIds = new Set(eligible.map(model => model.id));
  const outside = (access.configured_model_ids ?? []).filter(id => !eligibleIds.has(id));
  const group = groups.find(item => item.id === groupId);
  const draft = mode === 'default' ? null : mode === 'group' ? {modelGroupId: groupId} : selected;
  const hasBlocked = mode === 'custom' && selected.some(id => !eligibleIds.has(id));
  const tooMany = mode === 'custom' && selected.length > 256;
  const changed = mode === 'group' ? Boolean(group && group.id !== access.model_group_id &&
    group.model_ids.every(id => eligibleIds.has(id))) : restoring || Boolean(access.model_group_id) ||
    !sameModels(mode === 'default' ? null : selected, access.configured_model_ids);
  const canSave = mode !== null && !saving && !hasBlocked && !tooMany && changed;
  const toggle = (id: string, checked: boolean) => setSelected(list => checked ? [...list, id] : list.filter(model => model !== id));

  return <form aria-label={employee ? '编辑员工授权' : '编辑部门授权'} onSubmit={event => {
    event.preventDefault();
    if (canSave) { setSaving(true); submit(draft); }
  }}>
    {(employee || groups.length > 0 || access.model_group_id) && <fieldset className="model-access-mode" disabled={saving}>
      <legend>授权方式</legend>
      {employee && <label><input type="radio" name="accessMode" value="default" checked={mode === 'default'}
        onChange={() => setMode('default')} />使用企业默认</label>}
      <label><input type="radio" name="accessMode" value="custom" checked={mode === 'custom'}
        onChange={() => setMode('custom')} />{employee ? '个人自定义' : '选择模型'}</label>
      {(groups.length > 0 || access.model_group_id) && <label><input type="radio" name="accessMode" value="group"
        checked={mode === 'group'} onChange={() => setMode('group')} />使用模型分组</label>}
    </fieldset>}
    {employee && ceiling && !sameModels(ceiling, access.department_model_ids) &&
      <ModelIds title="待保存方式的部门上限" ids={ceiling} />}
    {mode === null ? <p>请核对后选择授权方式并保存，系统不会自动恢复权限。</p> :
      mode === 'custom' ? <fieldset disabled={saving}>
      <legend>{employee ? '待保存的个人模型' : '待保存的部门模型上限'}</legend>
      <p>{employee ? '可选范围由当前目录和所属部门决定。自定义空名单表示个人无模型。' :
        '部门名单限定所属员工可用的模型范围。'}</p>
      {eligible.length === 0 && <p>{catalog.items.length === 0 ? '目录中没有可分配的模型。' : '当前部门上限内没有可选模型。'}</p>}
      <div className="model-access-options">
        {eligible.map(model => <label key={model.id}>
          <input type="checkbox" name="modelId" value={model.id} checked={selected.includes(model.id)}
            onChange={event => toggle(model.id, event.target.checked)} />
          <span>{model.display_name}<code>{model.id}</code></span>
        </label>)}
        {outside.map(id => <label key={id}>
          <input type="checkbox" name="modelId" value={id} checked={selected.includes(id)}
            onChange={event => toggle(id, event.target.checked)} />
          <span>已配置 · 当前不可选<code>{id}</code></span>
        </label>)}
      </div>
      {hasBlocked && <p>如需保存新的自定义名单，请先取消勾选当前不可选的模型。</p>}
      {tooMany && <p>每个名单最多可保存 256 个模型。</p>}
    </fieldset> : mode === 'group' ? <fieldset disabled={saving}>
      <legend>选择模型分组</legend>
      <label className="workspace-select">模型分组<select name="modelGroupId" value={groupId} onChange={event => setGroupId(event.target.value)}>
        <option value="">请选择分组</option>
        {groupId && !group && <option value={groupId} disabled>{assignedGroupName(groups, access) ?? '当前分组暂不可读'}</option>}
        {groups.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      {group && <ModelIds title="分组模型" ids={group.model_ids} />}
      {group?.model_ids.some(id => !eligibleIds.has(id)) && <p>该分组包含当前不可分配的模型，请核对目录和授权范围。</p>}
    </fieldset> : <p>保存后将清除个人覆盖，沿用企业默认名单，并继续受当前部门上限限制。</p>}
    <button className="solid-admin-button" disabled={!canSave} type="submit">
      {saving ? '正在保存…' : employee ? '保存员工授权' : '保存部门授权'}
    </button>
  </form>;
}
