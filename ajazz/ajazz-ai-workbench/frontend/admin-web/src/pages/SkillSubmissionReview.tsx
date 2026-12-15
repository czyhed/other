import {useState, type FormEvent} from 'react';
import type {SkillSubmission, SubmissionDecision} from '../api/skills';
import {maxSkillDepartments} from '../api/skills';
import {DataState} from '../components/DataState';
import type {Department} from '../rosterApi';

export const skillStatus = {pending: '审核中', published: '已发布', rejected: '已驳回', withdrawn: '已下架'};
export const reviewOutcome = (value: boolean | null) => value === null ? '未审核' : value ? '已通过' : '未通过';
export type SkillListState<T> = {kind: 'ready'; items: T[]} | {kind: 'loading' | 'unavailable' | 'forbidden'};

export function SkillSubmissionReview({item, departments, departmentNames, canManage, busy, decide, showError, refresh}: {
  item: SkillSubmission; departments: SkillListState<Department>; departmentNames: Map<string, string>;
  canManage: boolean; busy: boolean; decide: (decision: SubmissionDecision) => void;
  showError: (message: string) => void; refresh: () => void;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const editable = canManage && item.status === 'pending';
  function reject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = String(new FormData(event.currentTarget).get('reason') ?? '').trim();
    if (!reason) return showError('请填写驳回理由。');
    decide({action: 'reject', reason});
  }
  return <div className="v3-form">
    <p><strong>{item.skill_name}</strong> · {item.version} · {skillStatus[item.status]}</p>
    <p>{item.description}</p>
    <div>审核包 · {item.size_bytes.toLocaleString('zh-CN')} 字节<br />SHA-256 <code style={{overflowWrap: 'anywhere'}}>{item.sha256}</code></div>
    {editable && <div><a className="v3-btn" href={`/api/admin/skills/submissions/${encodeURIComponent(item.id)}/package`}
      download={`${item.skill_name}-${item.version}.zip`}>下载审核包</a></div>}
    {([['content-review', '内容审核', item.content_passed], ['security-review', '安全复核', item.security_passed]] as const).map(([action, title, passed]) =>
      <fieldset key={action} disabled={busy}><legend>{title}</legend><div className="v3-unit"><output>{reviewOutcome(passed)}</output>
        {editable && <>{[true, false].map(result => <button key={String(result)} type="button" className="v3-btn"
          disabled={passed === result} onClick={() => decide({action, passed: result})}>{result ? '通过' : '不通过'}</button>)}</>}
      </div></fieldset>)}
    {item.status === 'rejected' && <p>驳回理由：{item.rejection_reason}</p>}
    {editable && <form className="v3-form" noValidate onSubmit={reject}><label>驳回理由
      <textarea className="v3-field" name="reason" rows={2} maxLength={4096} required disabled={busy} /></label>
      <div className="v3-dialog-actions"><button type="submit" className="v3-btn" disabled={busy}>驳回</button></div>
    </form>}
    {editable && item.content_passed && item.security_passed && <fieldset disabled={busy}><legend>发布部门</legend>
      {departments.kind !== 'ready' ? <DataState kind={departments.kind} retry={departments.kind === 'unavailable' ? refresh : undefined} /> :
        !departments.items.length ? <DataState kind="empty" title="暂无可选部门" /> : <>
          <div className="v3-choices">{departments.items.map(({id}) => <label key={id} className="v3-choice">
            <input type="checkbox" name="department_ids" value={id} checked={selected.includes(id)} onChange={event => {
              const checked = event.currentTarget.checked;
              setSelected(ids => checked ? [...ids, id] : ids.filter(value => value !== id));
            }} />{departmentNames.get(id)}</label>)}</div>
          <div className="v3-dialog-actions"><button type="button" className="v3-btn v3-btn-primary"
            disabled={!selected.length || selected.length > maxSkillDepartments || busy}
            onClick={() => decide({action: 'publish', department_ids: selected})}>通过并发布</button></div>
        </>}
    </fieldset>}
  </div>;
}
