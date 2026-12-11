import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Icon } from '@ajazz/ui';
import { V3Dialog, V3PanelHead, V3Table, V3Tabs } from '../features/AdminV3';
import { AdminError } from '../api/adminHttp';
import {
  loadSkillDepartments, loadSkills, maxSkillDepartments, maxSkillPackageBytes, publishSkill, signingNotConfigured, versionPattern,
  withdrawSkill, type CompanySkill,
} from '../api/skills';
import { DataState } from '../components/DataState';
import type { Department } from '../rosterApi';
import type { FeaturePageProps } from '../shell/page';

const skillTabs = [['skills', 'Skill 列表'], ['preview', 'AI 工作台预览']] as const;
const publicationTime = new Intl.DateTimeFormat('zh-CN', {dateStyle: 'medium', timeStyle: 'short'});

type ReadState<T> = {kind: 'ready'; items: T[]} | {kind: 'loading' | 'unavailable' | 'forbidden'};
type Review =
  | {action: 'publish'; file: File; version: string; departments: Department[]}
  | {action: 'withdraw'; release: CompanySkill};
type Notice = {kind: 'success' | 'error'; text: string};

function SkillReview({review, scope, busy, onCancel, onConfirm}: {
  review: Review; scope: (ids: string[]) => string; busy: boolean; onCancel: () => void; onConfirm: () => void;
}) {
  return <div className="v3-form">
    <dl>
      {review.action === 'withdraw' && <><dt>Skill</dt><dd>{review.release.skill_name}</dd></>}
      <dt>版本</dt><dd>{review.action === 'publish' ? review.version : review.release.version}</dd>
      <dt>发布范围</dt><dd>{review.action === 'publish' ? review.departments.map(({name}) => name).join('、') : scope(review.release.department_ids)}</dd>
    </dl>
    {review.action === 'withdraw' && <p>撤回后，员工将无法从工作台下载此版本。</p>}
    <div className="v3-dialog-actions">
      <button className="v3-btn" type="button" onClick={onCancel} disabled={busy}>取消</button>
      <button className="v3-btn v3-btn-primary" type="button" onClick={onConfirm} disabled={busy}>
        {busy ? '正在提交…' : review.action === 'publish' ? '确认发布' : '确认撤回'}
      </button>
    </div>
  </div>;
}

export function SkillsPage({csrf, expire, signal}: FeaturePageProps) {
  const [list, setList] = useState<ReadState<CompanySkill>>({kind: 'loading'});
  const [departments, setDepartments] = useState<ReadState<Department>>({kind: 'loading'});
  const [revision, setRevision] = useState(0);
  const [review, setReview] = useState<Review | null>(null);
  const [tab, setTab] = useState<typeof skillTabs[number][0]>('skills');
  const [creating, setCreating] = useState(false);
  const [detail, setDetail] = useState<CompanySkill | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    const readSignal = AbortSignal.any([signal, controller.signal]);

    async function read<T>(load: (signal: AbortSignal) => Promise<T[]>, set: (state: ReadState<T>) => void) {
      set({kind: 'loading'});
      try {
        const items = await load(readSignal);
        if (!readSignal.aborted) set({kind: 'ready', items});
      } catch (error) {
        if (readSignal.aborted) return;
        const status = error instanceof AdminError ? error.status : 0;
        if (status === 401) expire();
        else set({kind: status === 403 ? 'forbidden' : 'unavailable'});
      }
    }

    void read(loadSkills, setList);
    void read(loadSkillDepartments, setDepartments);
    return () => controller.abort();
  }, [expire, revision, signal]);

  function refresh() {
    setList({kind: 'loading'});
    setRevision(value => value + 1);
  }
  const departmentNames = new Map(departments.kind === 'ready' ? departments.items.map(({id, name}) => [id, name]) : []);
  const scope = (ids: string[]) => ids.map(id => departmentNames.get(id) ?? id).join('、');
  const showError = (text: string) => setNotice({kind: 'error', text});

  function reviewPublish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (review || pending.current || departments.kind !== 'ready') return;
    const data = new FormData(event.currentTarget);
    const file = data.get('package');
    const version = String(data.get('version') ?? '').trim();
    const ids = new Set(data.getAll('department_ids'));
    const selected = departments.items.filter(({id}) => ids.has(id));

    if (!(file instanceof File) || !/\.zip$/i.test(file.name)) return showError('请选择原生 Skill ZIP 文件。');
    if (file.size < 1 || file.size > maxSkillPackageBytes) return showError('ZIP 文件大小须大于 0 且不超过 4 MiB。');
    if (!versionPattern.test(version)) return showError('请填写有效版本，最多 64 个字符。');
    if (selected.length < 1 || selected.length > maxSkillDepartments) return showError('请选择 1 至 200 个目标部门。');

    setNotice(null);
    setReview({action: 'publish', file, version, departments: selected});
  }

  function reviewWithdrawal(release: CompanySkill) {
    if (review || pending.current) return;
    setNotice(null);
    setReview({action: 'withdraw', release});
  }

  async function confirmChange() {
    if (!review || pending.current || signal.aborted) return;
    pending.current = true;
    setBusy(true);
    const action = review.action === 'publish' ? '发布' : '撤回';
    try {
      if (review.action === 'publish') {
        await publishSkill(review.file, review.version, review.departments.map(({id}) => id), csrf, signal);
      } else {
        await withdrawSkill(review.release.id, csrf, signal);
      }
      if (signal.aborted) return;
      if (review.action === 'publish') {
        form.current?.reset();
        setCreating(false);
        setTab('skills');
      }
      setNotice({kind: 'success', text: `${action}成功。`});
      refresh();
    } catch (error) {
      if (signal.aborted) return;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) expire();
      else if (status === 403) showError(`无权限${action} Skill。`);
      else if (status === 404) {
        showError(review.action === 'publish' ? '所选部门已不可用，请重新选择。' : '该 Skill 版本已不可用。');
        refresh();
      } else if (status === 409) showError('该 Skill 版本已存在，请使用新版本。');
      else if (status === 422) showError(review.action === 'publish' ? '发布请求未通过校验，请检查原生 Skill ZIP、版本和目标部门。' : '无法撤回该 Skill 版本。');
      else if (error instanceof AdminError && status === 503 && error.code === signingNotConfigured) {
        showError('服务端尚未配置 Skill 签名，暂时无法发布。');
      } else {
        showError(`${action}结果未确认，请核对发布记录后重试。`);
        refresh();
      }
    } finally {
      pending.current = false;
      if (!signal.aborted) {
        setReview(null);
        setBusy(false);
      }
    }
  }

  const available = list.kind === 'ready' ? list.items.filter(skill => skill.status === 'published') : [];
  const feedback = notice && <p className={notice.kind === 'error' ? 'v3-warning' : 'v3-notice'} role={notice.kind === 'error' ? 'alert' : 'status'}>{notice.text}</p>;
  function closeDialog() {
    if (pending.current) return;
    setReview(null);
    setCreating(false);
  }
  return <div className="admin-v3 v3-view">
    <div className="v3-toolbar"><V3Tabs label="Skill 管理视图" items={skillTabs} value={tab} onChange={setTab} />
      <button type="button" className="v3-btn v3-btn-primary" onClick={() => {setNotice(null); setCreating(true);}} disabled={list.kind !== 'ready'}>
        <Icon name="plus" size={14} />新建 Skill</button>
    </div>
    {!creating && feedback}
    {tab === 'skills' ? <section className="v3-card" aria-labelledby="skill-releases-title">
      <V3PanelHead id="skill-releases-title" title="Skill 列表" icon="grid"
        note={list.kind === 'ready' ? `共 ${list.items.length} 个版本` : undefined}
        action={<div className="v3-unit"><span className="v3-capsule">下发范围：所选部门</span>
          <button type="button" className="v3-btn" onClick={refresh}>刷新列表</button></div>} />
      {list.kind !== 'ready' ? <div className="v3-panel-content"><DataState kind={list.kind}
        retry={list.kind === 'unavailable' ? refresh : undefined} /></div> :
        <V3Table label="Skill 发布列表" columns={['Skill', '版本', '发布状态', '更新时间', ['操作', 'actions']]}
          empty={!list.items.length ? '暂无企业 Skill' : undefined}>
          {list.items.map(release => <tr key={release.id}>
            <th scope="row">{release.skill_name}<small className="v3-secondary">{scope(release.department_ids)}</small></th>
            <td>{release.version}</td><td><span className={`v3-status${release.status === 'published' ? ' v3-status-good' : ''}`}>
              {release.status === 'published' ? '已发布' : '已撤回'}</span></td>
            <td><time dateTime={release.published_at}>{publicationTime.format(new Date(release.published_at))}</time></td>
            <td className="v3-actions"><button type="button" className="v3-btn" onClick={() => setDetail(release)}>查看</button>{' '}
              {release.status === 'published' && <button type="button" className="v3-btn"
                aria-label={`撤回 ${release.skill_name} ${release.version}`} onClick={() => reviewWithdrawal(release)}>撤回</button>}</td>
          </tr>)}
        </V3Table>}
    </section> : <section className="v3-card" aria-labelledby="workbench-title">
      <V3PanelHead id="workbench-title" title="AI 工作台的可用 Skill" icon="grid" note={list.kind === 'ready' ? `共 ${available.length} 个已发布版本` : undefined} />
      {list.kind !== 'ready' ? <div className="v3-panel-content"><DataState kind={list.kind} retry={refresh} /></div> :
        <div className="v3-panel-content v3-skill-grid">
          {available.length ? available.map(release => <article key={release.id} className="v3-card v3-skill-card">
            <span className="v3-symbol"><Icon name="grid" size={16} /></span><h2>{release.skill_name}</h2>
            <small>{release.version} · {scope(release.department_ids)}</small>
            <button type="button" className="v3-btn" onClick={() => setDetail(release)}>查看 Skill</button>
          </article>) : <p className="v3-terms">暂无已发布 Skill。</p>}
        </div>}
    </section>}
    {detail && <V3Dialog title={detail.skill_name} onClose={() => setDetail(null)}>
      <div className="v3-form"><p><span className="v3-capsule">{detail.version}</span>{' '}
        <span className="v3-status">{detail.status === 'published' ? '已发布' : '已撤回'}</span></p>
        <p>发布范围：{scope(detail.department_ids)}</p>
        <p className="v3-terms">发布包的指令内容不通过管理列表公开。</p></div>
    </V3Dialog>}
    {(creating || review) && <V3Dialog title={review ? review.action === 'publish' ? '确认发布 Skill' : '确认撤回 Skill' : '新建 Skill'}
      onClose={closeDialog} busy={busy}>
      {creating && <div hidden={review !== null}>{feedback}{departments.kind !== 'ready' ? <DataState kind={departments.kind} message="发布需要读取目标部门。"
        retry={departments.kind === 'unavailable' ? refresh : undefined} /> : departments.items.length === 0 ?
        <DataState kind="empty" title="暂无可选部门" /> : <form ref={form} className="v3-form" onSubmit={reviewPublish} noValidate>
          <div className="v3-form-fields">
            <label>版本<input className="v3-field" name="version" maxLength={64} required /></label>
            <label>原生 Skill ZIP<input className="v3-field" type="file" name="package" accept=".zip,application/zip" required aria-describedby="skill-zip-hint" /></label>
          </div>
          <small id="skill-zip-hint">最大 4 MiB，ZIP 根目录须包含 SKILL.md。</small>
          <fieldset><legend>目标部门</legend><div className="v3-choices">
            {departments.items.map(({id, name}) => <label key={id} className="v3-choice"><input type="checkbox" name="department_ids" value={id} />{name}</label>)}
          </div></fieldset>
          <div className="v3-dialog-actions"><button type="submit" className="v3-btn v3-btn-primary">核对发布信息</button></div>
        </form>}</div>}
      {review && <SkillReview review={review} scope={scope} busy={busy} onConfirm={() => void confirmChange()}
        onCancel={() => { if (!pending.current) setReview(null); }} />}
    </V3Dialog>}
  </div>;
}
