import {useCallback, useEffect, useRef, useState, type FormEvent} from 'react';
import {AdminError} from '../api/adminHttp';
import {loadFirstLoginDefault, modelChoices, saveFirstLoginDefault, type FirstLoginDefault, type ModelCatalog, type ModelGroup} from '../api/modelAccess';
import {DataState} from '../components/DataState';
import type {FeaturePageProps} from '../shell/page';
import {V3PanelHead} from './AdminV3';
import {modelName} from './modelName';

type Props = FeaturePageProps & {groups: ModelGroup[]; groupsReady: boolean; catalog?: ModelCatalog;
  catalogIssue?: 'loading' | 'unavailable' | 'forbidden'; refreshCatalog: () => void};
type State = {kind: 'loading' | 'unavailable' | 'forbidden'} | {kind: 'ready'; value: FirstLoginDefault};

export function FirstLoginDefaultEditor({groups, groupsReady, catalog, catalogIssue, refreshCatalog, csrf, expire, signal}: Props) {
  const [state, setState] = useState<State>({kind: 'loading'});
  const [draft, setDraft] = useState<string[] | null>();
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [writeDisabled, setWriteDisabled] = useState(false);
  const [notice, setNotice] = useState<{text: string; confirmed?: boolean}>();
  const scope = useRef<AbortSignal>(null);
  const pending = useRef(false);
  const read = useCallback(async (readSignal: AbortSignal) => {
    setState({kind: 'loading'});
    try {
      const value = await loadFirstLoginDefault(readSignal);
      if (readSignal.aborted) return;
      setState({kind: 'ready', value});
      setDraft(undefined);
      setSearch('');
      return value;
    } catch (error) {
      if (readSignal.aborted) return;
      if (error instanceof AdminError && error.status === 401) expire();
      else setState({kind: error instanceof AdminError && error.status === 403 ? 'forbidden' : 'unavailable'});
    }
  }, [expire]);

  useEffect(() => {
    const controller = new AbortController();
    scope.current = AbortSignal.any([signal, controller.signal]);
    void read(scope.current);
    return () => controller.abort();
  }, [read, signal]);

  // Older servers return just the immutable group ID. A missing group is still enabled.
  const members = (value: FirstLoginDefault) => value.model_group_id === null ? null :
    value.model_ids ?? groups.find(group => group.id === value.model_group_id)?.model_ids ?? [];
  const saved = state.kind === 'ready' ? members(state.value) : null;
  const selected = draft === undefined ? saved : draft;
  const ids = selected ?? [];
  const matchesDraft = (value: string[] | null) => value === null || selected === null ? value === selected :
    value.length === selected.length && value.every(id => selected.includes(id));
  const choices = modelChoices(catalog);
  const outside = ids.filter(id => !choices.some(model => model.model_id === id));

  const canEdit = state.kind === 'ready' && Boolean(catalog?.writes_enabled) && !writeDisabled && !busy;
  const canSave = canEdit && !matchesDraft(saved) && (selected === null || (ids.length > 0 && ids.length <= 256 && !outside.length));
  const query = search.trim().toLocaleLowerCase();
  const visible = choices.filter(model => [modelName(model.name), model.model_id,
    catalog?.items.find(item => item.id === model.model_id)?.display_name ?? '']
    .some(value => value.toLocaleLowerCase().includes(query)));
  function change(next: string[] | null) {
    setDraft(next);
    setNotice(undefined);
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    const writeSignal = scope.current;
    if (!canSave || state.kind !== 'ready' || !writeSignal || writeSignal.aborted || pending.current) return;
    pending.current = true;
    setBusy(true);
    setNotice(undefined);
    try {
      const committed = await saveFirstLoginDefault(state.value.revision, selected, csrf, writeSignal);
      const current = await read(writeSignal);
      const confirmed = Boolean(current && current.revision === committed.revision &&
        current.model_group_id === committed.model_group_id && matchesDraft(members(committed)) && matchesDraft(members(current)));
      if (!writeSignal.aborted) setNotice({confirmed, text: confirmed ?
        '已保存并回读首次登录默认模型组。' : '提交结果尚未确认，请重新加载并核对当前配置。'});
    } catch (error) {
      if (writeSignal.aborted) return;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) {expire(); return;}
      if (status === 403) {setState({kind: 'forbidden'}); return;}
      if (error instanceof AdminError && error.code === 'model_access_writes_disabled') {
        setWriteDisabled(true);
        setNotice({text: '首次登录默认模型组当前为只读。服务器尚未开放写入，请在开放后重新加载页面。'});
      } else setNotice({text: status === 409 ? '默认模型组配置已变更，请在回读后重新选择再保存。' :
        status === 404 || status === 422 ? '默认模型组未保存，请核对模型组和企业模型目录。' : '提交结果尚未确认，请重新加载并核对当前配置。'});
      await read(writeSignal);
    } finally {
      pending.current = false;
      if (!writeSignal.aborted) setBusy(false);
    }
  }

  return <section className="v3-card" aria-labelledby="first-login-default-title" aria-busy={busy || state.kind === 'loading'}>
    <V3PanelHead id="first-login-default-title" title="首次登录默认模型组" icon="grid"
      action={<button type="button" className="v3-btn" disabled={busy || catalogIssue === 'loading'} onClick={refreshCatalog}>刷新可选模型</button>} />
    <div className="v3-panel-content v3-form">
      {catalog && <p>从模型目录的 {choices.length} 个模型中选择，保存为首次登录默认模型组。</p>}
      {catalogIssue && (catalogIssue === 'loading' ? <p role="status">正在读取可选模型…</p> :
        <DataState kind={catalogIssue} title="模型目录暂不可用" retry={refreshCatalog} />)}
      {catalog && !catalog.writes_enabled && <p role="status">首次登录默认模型组当前为只读。服务器尚未开放写入。</p>}
      {notice && <p role={notice.confirmed ? 'status' : 'alert'}>{notice.text}</p>}
      {state.kind !== 'ready' ? <DataState kind={state.kind} title={state.kind === 'unavailable' ? '首次登录默认模型组暂不可用' : undefined}
        retry={state.kind === 'unavailable' ? () => {if (scope.current && !scope.current.aborted) void read(scope.current);} : undefined} /> :
        <form className="v3-form" aria-label="编辑首次登录默认模型组" onSubmit={save}>
          <label className="v3-check-line"><input type="checkbox" name="firstLoginEnabled" checked={selected !== null}
            disabled={!canEdit} onChange={event => change(event.target.checked ? saved ?? [] : null)} />首次登录自动分配</label>
          <fieldset disabled={!canEdit}>
            <legend>默认组内模型</legend>
            <div className="v3-toolbar">
              <input className="v3-field" type="search" aria-label="搜索默认组模型" placeholder="搜索模型 ID 或名称" value={search}
                onChange={event => setSearch(event.target.value)} />
              <small aria-live="polite">已选 {ids.length} 个</small>
            </div>
            {catalog && !visible.length && <p>{choices.length ? '没有匹配的模型' : '目录中没有可分配的模型'}</p>}
            <div className="v3-choices">{visible.map(model => <label className="v3-choice" key={model.model_id}>
              <input type="checkbox" name="firstLoginModelId" value={model.model_id}
                checked={ids.includes(model.model_id)} onChange={event =>
                  change(event.target.checked ? [...ids, model.model_id] : ids.filter(id => id !== model.model_id))} />
              <span title={model.model_id}>{modelName(model.name)}</span>
            </label>)}
            {catalog && outside.map(id => <label className="v3-choice" key={id}>
              <input type="checkbox" checked onChange={() => change(ids.filter(item => item !== id))} />
              <span title={id}>{modelName(id)}（已移出目录）</span>
            </label>)}</div>
          </fieldset>
          {catalog && groupsReady && selected !== null && (outside.length > 0 || saved?.length === 0 && draft === undefined) ?
            <p role="alert">当前默认模型组已不可用，请移除失效模型并重新选择，或停用自动分配。</p> :
            selected !== null && !ids.length && <p role="status">请选择至少一个模型，或停用自动分配。</p>}
          {ids.length > 256 && <p role="alert">默认组最多可保存 256 个模型。</p>}
          <div><button className="v3-btn v3-btn-primary" type="submit" disabled={!canSave}>{busy ? '正在保存并回读…' : '保存首次登录默认模型组'}</button></div>
        </form>}
    </div>
  </section>;
}
