import {useEffect, useRef, useState, type FormEvent} from 'react';
import {Icon} from '@ajazz/ui';
import {V3Dialog, V3PanelHead, V3Table, V3Tabs} from '../features/AdminV3';
import {AdminError} from '../api/adminHttp';
import {
  decideSubmission, loadSkillDepartments, loadSkills, loadSubmissions, maxSkillPackageBytes, signingNotConfigured,
  submitSkill, versionPattern, withdrawSkill, type CompanySkill, type SkillSubmission, type SubmissionDecision,
} from '../api/skills';
import {DataState} from '../components/DataState';
import {departmentLabels, type Department} from '../rosterApi';
import type {FeaturePageProps} from '../shell/page';
import {reviewOutcome, SkillSubmissionReview, skillStatus, type SkillListState} from './SkillSubmissionReview';

const skillTabs = [['skills', 'Skill 列表'], ['submissions', '提交审核记录'], ['preview', 'AI 工作台预览']] as const;
const dateFormat = new Intl.DateTimeFormat('zh-CN', {dateStyle: 'medium', timeStyle: 'short'});
const time = (iso: string) => <time dateTime={iso}>{dateFormat.format(new Date(iso))}</time>;
type Dialog = {kind: 'create'} | {kind: 'review'; id: string} | {kind: 'detail' | 'withdraw'; release: CompanySkill};
type Notice = {kind: 'success' | 'error'; text: string};

export function SkillsPage({csrf, expire, signal, canManageSkills}: FeaturePageProps) {
  const [list, setList] = useState<SkillListState<CompanySkill>>({kind: 'loading'});
  const [departments, setDepartments] = useState<SkillListState<Department>>({kind: 'loading'});
  const [submissions, setSubmissions] = useState<SkillListState<SkillSubmission>>({kind: 'loading'});
  const [revision, setRevision] = useState(0);
  const [tab, setTab] = useState<typeof skillTabs[number][0]>('skills');
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    const readSignal = AbortSignal.any([signal, controller.signal]);
    async function read<T>(load: (signal: AbortSignal) => Promise<T[]>, set: (state: SkillListState<T>) => void) {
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
    void read(loadSubmissions, setSubmissions);
    void read(loadSkillDepartments, setDepartments);
    return () => controller.abort();
  }, [expire, revision, signal]);

  const refresh = () => setRevision(value => value + 1);
  const departmentNames = departmentLabels(departments.kind === 'ready' ? departments.items : []);
  const scope = (ids: string[]) => ids.map(id => departmentNames.get(id) ?? id).join('、');
  const showError = (text: string) => setNotice({kind: 'error', text});
  const open = (next: Dialog) => {setNotice(null); setDialog(next);};
  const close = () => {if (!pending.current) {setDialog(null); setNotice(null);}};

  async function mutate(label: string, operation: () => Promise<void>, closeOnSuccess = true) {
    if (!canManageSkills || pending.current || signal.aborted) return;
    pending.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await operation();
      if (signal.aborted) return;
      if (closeOnSuccess) {setDialog(null); refresh();}
      setNotice({kind: 'success', text: label === '提交' ? '已提交审核。' : `${label}成功。`});
    } catch (error) {
      if (signal.aborted) return;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) expire();
      else if (status === 403) showError(`无权限${label} Skill。`);
      else if (status === 422) showError(`${label}请求未通过校验，请检查填写的信息。`);
      else if (error instanceof AdminError && status === 503 && error.code === signingNotConfigured) {
        showError('服务端尚未配置 Skill 签名，暂时无法发布。');
      } else {
        showError(status === 404 ? '该记录或所选部门已不可用。' : status === 409 ?
          (label === '提交' ? '该 Skill 版本已存在，请使用新版本。' : '版本或审核记录已变更，请核对后重试。') : `${label}结果未确认，请核对记录后重试。`);
        refresh();
      }
    } finally {
      pending.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const file = data.get('package');
    const version = String(data.get('version') ?? '').trim();
    if (!(file instanceof File) || !/\.zip$/i.test(file.name)) return showError('请选择原生 Skill ZIP 文件。');
    if (file.size < 1 || file.size > maxSkillPackageBytes) return showError('ZIP 文件大小须大于 0 且不超过 4 MiB。');
    if (!versionPattern.test(version)) return showError('请填写有效版本，最多 64 个字符。');
    void mutate('提交', async () => {
      await submitSkill(file, version, csrf, signal);
      if (!signal.aborted) setTab('submissions');
    });
  }
  function decide(item: SkillSubmission, decision: SubmissionDecision) {
    if (item.status !== 'pending' || (decision.action === 'publish' && !(item.content_passed && item.security_passed))) return;
    const labels = {'content-review': '内容审核', 'security-review': '安全复核', 'reject': '驳回', 'publish': '发布'};
    void mutate(labels[decision.action], async () => {
      const updated = await decideSubmission(item, decision, csrf, signal);
      if (!signal.aborted) setSubmissions(state => state.kind !== 'ready' ? state :
        {kind: 'ready', items: state.items.map(row => row.id === updated.id ? updated : row)});
    }, decision.action === 'publish' || decision.action === 'reject');
  }
  const selected = dialog?.kind === 'review' && submissions.kind === 'ready' ? submissions.items.find(row => row.id === dialog.id) : null;
  const available = list.kind === 'ready' ? list.items.filter(skill => skill.status === 'published') : [];
  const feedback = notice && <p className={notice.kind === 'error' ? 'v3-warning' : 'v3-notice'} role={notice.kind === 'error' ? 'alert' : 'status'}>{notice.text}</p>;
  const stateView = (kind: 'loading' | 'unavailable' | 'forbidden') => <div className="v3-panel-content"><DataState kind={kind} retry={kind === 'unavailable' ? refresh : undefined} /></div>;
  const refreshButton = <button type="button" className="v3-btn" onClick={refresh}>刷新列表</button>;
  return <div className="admin-v3 v3-view">
    <div className="v3-toolbar"><V3Tabs label="Skill 管理视图" items={skillTabs} value={tab} onChange={setTab} />
      {canManageSkills && <button type="button" className="v3-btn v3-btn-primary" onClick={() => open({kind: 'create'})}>
        <Icon name="plus" size={14} />新建 Skill</button>}
    </div>
    {!dialog && feedback}
    {tab === 'skills' && <section className="v3-card" aria-labelledby="skill-releases-title">
      <V3PanelHead id="skill-releases-title" title="Skill 列表" icon="grid" note={list.kind === 'ready' ? `共 ${list.items.length} 个版本` : undefined}
        action={<div className="v3-unit"><span className="v3-capsule">下发范围：所选部门</span>{refreshButton}</div>} />
      {list.kind !== 'ready' ? stateView(list.kind) : <V3Table label="Skill 发布列表" columns={['Skill', '版本', '发布状态', '更新时间', ['操作', 'actions']]}
        empty={!list.items.length ? '暂无企业 Skill' : undefined}>
        {list.items.map(release => <tr key={release.id}>
          <th scope="row">{release.skill_name}<small className="v3-secondary">{scope(release.department_ids)}</small></th>
          <td>{release.version}</td><td><span className={`v3-status${release.status === 'published' ? ' v3-status-good' : ''}`}>{skillStatus[release.status]}</span></td>
          <td>{time(release.published_at)}</td><td className="v3-actions"><button type="button" className="v3-btn" onClick={() => open({kind: 'detail', release})}>查看</button>{' '}
            {canManageSkills && release.status === 'published' && <button type="button" className="v3-btn" aria-label={`撤回 ${release.skill_name} ${release.version}`}
              onClick={() => open({kind: 'withdraw', release})}>撤回</button>}</td>
        </tr>)}
      </V3Table>}
    </section>}
    {tab === 'submissions' && <section className="v3-card" aria-labelledby="skill-submissions-title">
      <V3PanelHead id="skill-submissions-title" title="提交审核记录" icon="grid" action={refreshButton} />
      {submissions.kind !== 'ready' ? stateView(submissions.kind) : <V3Table label="Skill 提交记录" columns={['Skill', '版本', '状态', '内容审核', '安全复核', '提交时间', ['操作', 'actions']]}
        empty={!submissions.items.length ? '暂无提交记录' : undefined}>
        {submissions.items.map(item => <tr key={item.id}><th scope="row">{item.skill_name}</th><td>{item.version}</td><td>{skillStatus[item.status]}</td>
          <td>{reviewOutcome(item.content_passed)}</td><td>{reviewOutcome(item.security_passed)}</td><td>{time(item.submitted_at)}</td>
          <td className="v3-actions"><button type="button" className="v3-btn" onClick={() => open({kind: 'review', id: item.id})}>{canManageSkills && item.status === 'pending' ? '审核' : '查看'}</button></td>
        </tr>)}
      </V3Table>}
    </section>}
    {tab === 'preview' && <section className="v3-card" aria-labelledby="workbench-title">
      <V3PanelHead id="workbench-title" title="AI 工作台的可用 Skill" icon="grid" note={list.kind === 'ready' ? `共 ${available.length} 个已发布版本` : undefined} />
      {list.kind !== 'ready' ? stateView(list.kind) : <div className="v3-panel-content v3-skill-grid">
        {available.length ? available.map(release => <article key={release.id} className="v3-card v3-skill-card">
          <span className="v3-symbol"><Icon name="grid" size={16} /></span><h2>{release.skill_name}</h2><small>{release.version} · {scope(release.department_ids)}</small>
          <button type="button" className="v3-btn" onClick={() => open({kind: 'detail', release})}>查看 Skill</button>
        </article>) : <p className="v3-terms">暂无已发布 Skill。</p>}
      </div>}
    </section>}
    {dialog?.kind === 'detail' && <V3Dialog title={dialog.release.skill_name} onClose={close}>
      <div className="v3-form"><p><span className="v3-capsule">{dialog.release.version}</span>{' '}<span className="v3-status">{skillStatus[dialog.release.status]}</span></p>
        <p>发布范围：{scope(dialog.release.department_ids)}</p><p className="v3-terms">发布包的指令内容不通过管理列表公开。</p></div>
    </V3Dialog>}
    {dialog?.kind === 'withdraw' && <V3Dialog title="确认撤回 Skill" onClose={close} busy={busy}>
      {feedback}<div className="v3-form"><dl><dt>Skill</dt><dd>{dialog.release.skill_name}</dd><dt>版本</dt><dd>{dialog.release.version}</dd>
        <dt>发布范围</dt><dd>{scope(dialog.release.department_ids)}</dd></dl><p>撤回后，员工将无法从工作台下载此版本。</p>
        <div className="v3-dialog-actions"><button type="button" className="v3-btn" onClick={close} disabled={busy}>取消</button>
          <button type="button" className="v3-btn v3-btn-primary" disabled={busy} onClick={() => void mutate('撤回', () => withdrawSkill(dialog.release.id, csrf, signal))}>确认撤回</button></div></div>
    </V3Dialog>}
    {dialog?.kind === 'create' && <V3Dialog title="新建 Skill" onClose={close} busy={busy}>
      {feedback}<form className="v3-form" onSubmit={upload} noValidate><div className="v3-form-fields">
        <label>版本<input className="v3-field" name="version" maxLength={64} required disabled={busy} /></label>
        <label>原生 Skill ZIP<input className="v3-field" type="file" name="package" accept=".zip,application/zip" required disabled={busy} aria-describedby="skill-zip-hint" /></label></div>
        <small id="skill-zip-hint">最大 4 MiB，ZIP 根目录须包含 SKILL.md。</small>
        <div className="v3-dialog-actions"><button type="submit" className="v3-btn v3-btn-primary" disabled={busy}>提交审核</button></div>
      </form>
    </V3Dialog>}
    {dialog?.kind === 'review' && <V3Dialog title="Skill 审核记录" onClose={close} busy={busy} scrollBody>
      {feedback}{submissions.kind !== 'ready' ? stateView(submissions.kind) : selected ? <SkillSubmissionReview key={selected.id} item={selected} departments={departments}
        departmentNames={departmentNames} canManage={canManageSkills} busy={busy} decide={decision => decide(selected, decision)} showError={showError} refresh={refresh} /> : <DataState kind="empty" title="该提交记录已不可用" />}
    </V3Dialog>}
  </div>;
}
