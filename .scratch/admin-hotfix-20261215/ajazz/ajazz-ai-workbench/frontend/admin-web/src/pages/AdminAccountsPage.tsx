import {useCallback, useEffect, useRef, useState, type FormEvent} from 'react';
import {Icon} from '@ajazz/ui';
import {AdminError} from '../api/adminHttp';
import {accountUsernamePattern, createAdminAccount, lastAccountPage, loadAdminAccountPage, resetAdminAccountCredential,
  setAdminAccountDingTalk, setAdminAccountEnabled, type AdminAccount, type AdminAccountPage} from '../api/adminAccounts';
import {DataState} from '../components/DataState';
import {V3Dialog, V3PanelHead, V3Table} from '../features/AdminV3';
import type {FeaturePageProps} from '../shell/page';
import './AdminAccountsPage.css';

const actionLabel = {create: '创建', enable: '启用', disable: '停用', reset: '重置密码', bind: '绑定钉钉', unbind: '解除绑定'};
const actionHelp = {
  disable: '停用后，该账号无法进入管理后台，旧会话在下次请求时被拒绝。',
  enable: '启用后，该账号需要重新登录；已失效的旧会话不会恢复。',
  reset: '旧密码和已签发的会话将失效。请通过受控渠道交付新密码。',
  bind: '请使用已独立核实的本企业钉钉稳定身份标识（unionId），不要使用员工姓名、工号或昵称。变更绑定后，该账号需重新登录。',
  unbind: '解除后，该账号不再获准通过当前绑定扫码登录，已签发的会话将失效。',
};
type Action = {kind: 'create'} | {kind: keyof typeof actionHelp; target: AdminAccount};
type Readback = {saved: AdminAccount; action: Action['kind']} | {warning: string};
type Feedback = {kind: 'success' | 'warning'; message: string};
type AccountList = {kind: 'loading' | 'forbidden'} | {kind: 'unavailable'; requested: number; readback?: Readback} |
  {kind: 'ready'; value: AdminAccountPage};
const statusOf = (error: unknown) => error instanceof AdminError ? error.status : undefined;
const warning = (message: string): Feedback => ({kind: 'warning', message});

function readbackNotice(result: Readback, list: AdminAccountPage): Feedback {
  if ('warning' in result) return warning(result.warning);
  const {saved, action} = result;
  const row = list.items.find(entry => entry.id === saved.id);
  if (!row) return warning(`服务器已接受${actionLabel[action]}「${saved.username}」，当前页未显示该账号。请核对其他分页。`);
  if (row.generation !== saved.generation || row.username !== saved.username || row.enabled !== saved.enabled ||
      row.dingtalk_bound !== saved.dingtalk_bound) {
    return warning('回读的账号状态与写入响应不同，请核对最新列表。');
  }
  return {kind: 'success', message: `已${actionLabel[action]}并回读账号「${row.username}」。`};
}

function writeWarning(error: unknown, action: Action['kind']) {
  if (error instanceof AdminError && error.code === 'stale_generation') return '账号已变更，已读取最新列表。请重新确认目标和操作。';
  const status = statusOf(error);
  if (status === 404) return '目标账号已不存在，请重新核对最新列表。';
  if (status === 409 && action === 'create') return '账号名不可用，请使用其他管理员账号。';
  if (status === 409 && action === 'bind') return '该 unionId 无法绑定，请重新核实身份或检查是否已授权给其他管理员。';
  if (status === 422) return '提交格式未通过校验，请核对输入后重新提交。';
  return '操作结果未确认，请先核对最新列表，再决定是否重新提交。';
}

function CredentialField({label, busy}: {label: string; busy: boolean}) {
  return <label>{label}<input className="v3-field" name="password" type="password" autoComplete="new-password"
    required minLength={16} maxLength={256} disabled={busy} /></label>;
}

function readInput(form: HTMLFormElement, name: string, clear = false) {
  const input = form.elements.namedItem(name) as HTMLInputElement;
  const value = input.value;
  if (clear) input.value = '';
  return value;
}

function writeAccount(action: Action, form: HTMLFormElement, csrf: string, signal: AbortSignal) {
  switch (action.kind) {
    case 'create':
      return createAdminAccount(readInput(form, 'username'), readInput(form, 'password', true), csrf, signal);
    case 'reset':
      return resetAdminAccountCredential(action.target, readInput(form, 'password', true), csrf, signal);
    case 'bind':
      return setAdminAccountDingTalk(action.target, readInput(form, 'stable_user_id', true), csrf, signal);
    case 'unbind':
      return setAdminAccountDingTalk(action.target, null, csrf, signal);
    case 'enable':
    case 'disable':
      return setAdminAccountEnabled(action.target, action.kind === 'enable', csrf, signal);
  }
}

export function AdminAccountsPage({csrf, expire, signal}: FeaturePageProps) {
  const [page, setPage] = useState(1);
  const [state, setState] = useState<AccountList>({kind: 'loading'});
  const [action, setAction] = useState<Action>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Feedback>();
  const pending = useRef(false);
  const load = useCallback(async (requested: number, readback?: Readback, preserveRows = false) => {
    if (signal.aborted) return;
    if (!preserveRows) {setState({kind: 'loading'}); setNotice(undefined);}
    try {
      const createdId = readback && 'saved' in readback && readback.action === 'create' ? readback.saved.id : undefined;
      const {page: current, value} = await loadAdminAccountPage(requested, signal, createdId);
      if (!signal.aborted) {
        setPage(current); setState({kind: 'ready', value});
        setNotice(readback ? readbackNotice(readback, value) : undefined);
      }
    } catch (error) {
      if (signal.aborted) return;
      if (statusOf(error) === 401) expire();
      else if (statusOf(error) === 403) {setNotice(undefined); setState({kind: 'forbidden'});}
      else {
        setState({kind: 'unavailable', requested, readback});
        setNotice(readback ? warning('操作结果尚未回读确认。重试只会读取列表，不会再次提交。') : undefined);
      }
    }
  }, [expire, signal]);
  useEffect(() => {void load(1);}, [load]);
  const data = state.kind === 'ready' ? state.value : undefined;
  const last = data ? lastAccountPage(data.total) : 1;
  const open = (next: Action) => {setNotice(undefined); setAction(next);};
  const close = () => {if (!pending.current) setAction(undefined);};
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || signal.aborted || !action || !data) return;
    const form = event.currentTarget;
    pending.current = true;
    setBusy(true);
    try {
      let readback: Readback;
      try {
        const saved = await writeAccount(action, form, csrf, signal);
        readback = {saved, action: action.kind};
      } catch (error) {
        if (signal.aborted) return;
        const status = statusOf(error);
        if (status === 401) {expire(); return;}
        if (status === 403) {setState({kind: 'forbidden'}); return;}
        readback = {warning: writeWarning(error, action.kind)};
        if (status === 503) {
          setState({kind: 'unavailable', requested: page, readback});
          setNotice(warning('本次操作未确认。重试只会读取列表，不会再次提交。'));
          return;
        }
      }
      await load(page, readback, true);
    } finally {
      pending.current = false;
      if (!signal.aborted) {setAction(undefined); setBusy(false);}
    }
  }
  return <div className="admin-v3 v3-view">
    <section className="v3-card" aria-labelledby="admin-title">
      <V3PanelHead id="admin-title" title="后台管理员" icon="users" note={data && `共 ${data.total} 个`}
        action={data && <button type="button" className="v3-btn v3-btn-primary" onClick={() => open({kind: 'create'})}>
          <Icon name="plus" size={14} />新建管理员</button>} />
      {notice && <p className={`v3-panel-content ${notice.kind === 'warning' ? 'v3-warning' : 'v3-notice'}`}
        role={notice.kind === 'warning' ? 'alert' : 'status'}>{notice.message}</p>}
      {state.kind !== 'ready' ? <div className="v3-panel-content"><DataState kind={state.kind}
        title={state.kind === 'unavailable' ? '后台账号管理暂不可用' : undefined}
        message={state.kind === 'unavailable' ? '当前环境未能提供后台账号管理，无法读取或修改后台账号。' : undefined}
        retry={state.kind === 'unavailable' ? () => void load(state.requested, state.readback) : undefined} /></div> : <>
        <V3Table label="普通管理员名单" columns={['后台账号', '角色', '账号状态', '钉钉扫码授权', ['操作', 'actions']]}
          empty={!state.value.items.length ? '暂无普通管理员账号' : undefined}>
          {state.value.items.map(row => <tr key={row.id}>
            <th scope="row">{row.username}</th><td>普通管理员</td>
            <td><span className={`v3-chip${row.enabled ? ' v3-direct' : ''}`}>{row.enabled ? '已启用' : '已停用'}</span></td>
            <td><span className={`v3-chip${row.dingtalk_bound ? ' v3-direct' : ''}`}>{row.dingtalk_bound ? '已绑定' : '未绑定'}</span></td>
            <td className="v3-actions"><button type="button" className="v3-btn"
              onClick={() => open({kind: row.enabled ? 'disable' : 'enable', target: row})}>{row.enabled ? '停用' : '启用'}</button>{' '}
              <button type="button" className="v3-btn" onClick={() => open({kind: 'reset', target: row})}>重置密码</button>{' '}
              <button type="button" className="v3-btn" onClick={() => open({kind: row.dingtalk_bound ? 'unbind' : 'bind', target: row})}>
                {row.dingtalk_bound ? '解除绑定' : '绑定钉钉'}</button></td>
          </tr>)}
        </V3Table>
        {last > 1 && <div className="v3-panel-content v3-dialog-actions" role="group" aria-label="后台管理员分页">
          <button type="button" className="v3-btn" onClick={() => void load(page - 1)} disabled={page === 1}>上一页</button>
          <span>第 {page} / {last} 页</span>
          <button type="button" className="v3-btn" onClick={() => void load(page + 1)} disabled={page === last}>下一页</button>
        </div>}
      </>}
    </section>
    <p className="v3-terms">后台账号独立于员工工作台账号。恢复超级管理员由部署侧管理和恢复，不在此页创建、停用或降权。</p>
    {action && <V3Dialog title={action.kind === 'create' ? '新建管理员' : `${actionLabel[action.kind]}管理员账号`} busy={busy} onClose={close}>
      <form className="v3-form admin-accounts-form" onSubmit={submit}>
        {action.kind === 'create' ? <>
          <p className="v3-terms">只创建普通管理员账号。请通过受控渠道交付初始密码。</p>
          <label>管理员账号<input className="v3-field" name="username" required maxLength={128} pattern={accountUsernamePattern}
            autoComplete="off" autoCapitalize="none" spellCheck={false} disabled={busy} /></label>
          <CredentialField label="初始密码" busy={busy} />
          <p className="v3-terms">账号使用小写字母、数字、点、下划线或连字符，并以字母或数字开头。密码长度为 16 至 256 个字符。</p>
        </> : <>
          <p className="admin-accounts-target">目标后台账号：<strong>{action.target.username}</strong></p>
          <p className="v3-terms">{actionHelp[action.kind]}</p>
          {action.kind === 'reset' && <CredentialField label="新密码（16 至 256 个字符）" busy={busy} />}
          {action.kind === 'bind' && <>
            <label>已核实的企业 unionId<input className="v3-field" name="stable_user_id" pattern={'[\\x21-\\x7e]{1,256}'}
              autoComplete="off" autoCapitalize="none" spellCheck={false} required maxLength={256} disabled={busy} /></label>
            <label className="v3-check-line"><input type="checkbox" required disabled={busy} />我已核实该 unionId 属于目标管理员</label>
          </>}
        </>}
        {busy && <p className="v3-terms" role="status">正在提交并回读账号列表…</p>}
        <div className="v3-dialog-actions"><button className="v3-btn" type="button" disabled={busy} onClick={close}>取消</button>
          <button className="v3-btn v3-btn-primary" type="submit" disabled={busy}>确认{actionLabel[action.kind]}</button></div>
      </form>
    </V3Dialog>}
  </div>;
}
