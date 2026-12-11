import { useEffect, useRef, useState, type FormEvent } from 'react';
import { routeHref } from './shell/navigation';
import type { FeaturePageProps } from './shell/page';
import { Icon, StatusPill } from '@ajazz/ui';
import { DataState } from './components/DataState';
import * as api from './rosterApi';
import './EmployeesPage.css';

const field = (data: FormData, name: string) => String(data.get(name) ?? '').trim();
type RosterProps = Pick<FeaturePageProps, 'csrf' | 'expire' | 'signal'>;

export function EmployeesPage({csrf, expire, signal}: RosterProps) {
  return <div className="roster-content workspace-report">
    <Roster csrf={csrf} expire={expire} signal={signal} />
  </div>;
}

type Editor = {kind:'add'} | {kind:'department'|'status'; employee:api.Employee};
type Load = {kind:'loading'|'failed'|'forbidden'|'unconfigured'} | {kind:'ready'; roster:api.Roster};
const statusLabel = (s:string) => ({active:'在职', disabled:'已停用', suspended:'已挂起'})[s] ?? '未知状态';
const verificationLabel = (status: api.Employee['verification_status']) =>
  status === 'verified' ? '已核验' : status === 'pending' ? '待扫码核验' : '核验状态未知';

function EmployeeDetails({employee, onClose}: {employee: api.Employee; onClose: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const scope = {employeeId: employee.id};

  return <dialog ref={dialog} className="admin-card roster-details" aria-labelledby="roster-details-title" onClose={onClose}>
    <div className="card-heading">
      <h3 id="roster-details-title">员工详情</h3>
      <button type="button" className="quiet-admin-button" onClick={() => dialog.current?.close()}>关闭详情</button>
    </div>
    <dl>
      <dt>员工姓名</dt><dd>{employee.name}</dd>
      <dt>员工ID</dt><dd>{employee.id}</dd>
      <dt>所属部门</dt><dd>{employee.department}</dd>
      <dt>在职状态</dt><dd>{statusLabel(employee.status)}</dd>
      <dt>身份核验</dt><dd>{verificationLabel(employee.verification_status)}</dd>
    </dl>
    <nav className="card-actions roster-detail-links" aria-label="员工相关页面">
      <a className="quiet-admin-button" href={routeHref('usage', scope)}>查看用量</a>
      <a className="quiet-admin-button" href={routeHref('calls', scope)}>查看调用日志</a>
      <a className="quiet-admin-button" href={routeHref('models', scope)}>模型管理</a>
    </nav>
  </dialog>;
}

function Roster({csrf, expire, signal}: RosterProps) {
  const [page, setPage] = useState(1);
  const [generation, setGeneration] = useState(0);
  const [load, setLoad] = useState<Load>({kind:'loading'});
  const [editor, setEditor] = useState<Editor | null>(null);
  const [detailsId, setDetailsId] = useState<string | null>(null);
  const employeeDetails = load.kind === 'ready' && load.roster.items.find(employee => employee.id === detailsId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [formError, setFormError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    const readSignal = AbortSignal.any([signal, controller.signal]);
    api.loadRoster(page, readSignal).then(roster => {
      if (readSignal.aborted) return;
      const last = Math.max(1, Math.ceil(roster.total/api.PAGE_SIZE));
      if (page > last) setPage(last); else setLoad({kind:'ready', roster});
    }).catch(error => {
      if (readSignal.aborted) return;
      if (error instanceof api.AdminError && error.status === 401) expire();
      else setLoad({kind: error instanceof api.AdminError && error.status === 403 ? 'forbidden' :
        error instanceof api.AdminError && error.unconfigured ? 'unconfigured' : 'failed'});
    });
    return () => controller.abort();
  }, [page, generation, expire, signal]);
  const refresh = (next = page) => {
    setDetailsId(null);
    setLoad({kind:'loading'}); setEditor(null); setFormError(''); setPage(next); setGeneration(n=>n+1);
  };
  const open = (next: Editor) => {setNotice(''); setFormError(''); setEditor(next);};
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!editor || busy || signal.aborted) return;
    const data = new FormData(e.currentTarget); setFormError('');
    if (editor.kind === 'add' && (!field(data,'name') || !field(data,'stable_user_id'))) { setFormError('请输入姓名和可核对的稳定身份。'); return; }
    const dep = field(data,'department_id');
    if (editor.kind === 'department' && (!dep || dep === editor.employee.department_id)) {setFormError('请选择不同的目标部门。'); return;}
    setBusy(true);
    try {
      let message: string;
      if (editor.kind === 'add') {
        const created = await api.addEmployee({stable_user_id:field(data,'stable_user_id'), name:field(data,'name'), ...(dep && {department_id:dep})},csrf,signal);
        message = created ? '已预登记。需员工本人扫码，核验本企业身份后才能使用工作台。' : '此身份已存在，原档案未更改。请在名册中编辑。';
      } else if (editor.kind === 'department') {
        await api.updateEmployee(editor.employee.id, {department_id:dep}, csrf, signal); message = '部门已更新。';
      } else {
        const status = editor.employee.status === 'active' ? 'disabled' : 'active';
        await api.updateEmployee(editor.employee.id, {status}, csrf, signal); message = status === 'disabled' ? '员工已停用。' : '员工已恢复。';
      }
      if (!signal.aborted) {setNotice(message); refresh(editor.kind === 'add' ? 1 : page);}
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof api.AdminError && error.status === 401) {expire(); return;}
      if (error instanceof api.AdminError && (error.status === 403 || error.unconfigured)) {
        setEditor(null); setNotice(''); setLoad({kind:error.unconfigured?'unconfigured':'forbidden'});
      } else if (error instanceof api.AdminError && [400,409,422].includes(error.status)) {
        setFormError('未能保存。请核对本企业钉钉稳定身份和部门后重试。');
      } else {
        setNotice('提交结果未确认，请先刷新名册再决定是否重试。'); refresh();
      }
    } finally { if (!signal.aborted) setBusy(false); }
  }
  return <>
    {notice && <p className="roster-feedback" role="status">{notice}</p>}
    {load.kind === 'loading' ? <DataState kind="loading" title="正在加载名册…" /> :
     load.kind === 'failed' ? <DataState kind="unavailable" title="无法加载员工名册" message="服务暂不可用或返回了无效数据；未展示旧名册。" retry={()=>refresh()} /> :
     load.kind === 'unconfigured' ? <DataState kind="unavailable" title="人员管理未配置" retry={()=>refresh()} /> :
     load.kind === 'forbidden' ? <DataState kind="forbidden" title="无权限执行此名册操作" message="请确认账号的名册权限，再重新加载。" retry={()=>refresh()} /> :
     load.kind === 'ready' && <>
       {editor && <form className="admin-card roster-form" onSubmit={save} autoComplete="off">
         <h3>{editor.kind === 'add' ? '预登记普通员工' : `${editor.kind === 'department' ? '调整部门' : editor.employee.status === 'active' ? '停用员工' : '恢复员工'} · ${editor.employee.name}`}</h3>
         {editor.kind === 'add' && <><p>填写本企业员工的钉钉稳定标识（UnionID）。保存只会预登记，员工需本人扫码完成核验。若没有可靠的标识，请先让员工扫码建档，勿凭姓名认领档案。</p>
           <label>员工姓名<input name="name" required disabled={busy} /></label><label>钉钉稳定身份<input name="stable_user_id" required spellCheck={false} disabled={busy} /></label></>}
         {editor.kind !== 'status' && <label>所属部门<select name="department_id" defaultValue={editor.kind === 'department' ? editor.employee.department_id : ''} disabled={busy}>
           {editor.kind === 'add' && <option value="">待分配（由服务端分配）</option>}
           {load.roster.departments.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}
         </select></label>}
         {editor.kind === 'status' && <p>{editor.employee.status === 'active' ? '停用后保留档案，并阻止后续工作台登录和服务端访问；已打开的本地窗口不会被远程关闭。' : '恢复仅将员工设为在职，不会改变核验状态；待核验员工仍需本人扫码。'}</p>}
         {formError && <p role="alert" className="roster-error">{formError}</p>}
         <div className="card-actions"><button className="solid-admin-button" disabled={busy}>{busy ? '正在提交…' : editor.kind === 'add' ? '保存员工' : editor.kind === 'department' ? '保存部门' : editor.employee.status === 'active' ? '确认停用' : '确认恢复'}</button>
           <button type="button" className="quiet-admin-button" disabled={busy} onClick={()=>setEditor(null)}>取消</button></div>
       </form>}
       <section className="workspace-panel roster-card" aria-labelledby="roster-title">
         <header className="workspace-panel-head"><h2 id="roster-title">员工名册</h2><small>可管理的员工 · {load.roster.total} 人</small>
           <div className="card-actions workspace-panel-action"><button className="workspace-button" disabled={!!editor} onClick={()=>{setNotice('');refresh();}}>刷新名册</button>
             <button className="solid-admin-button" disabled={!!editor} onClick={()=>open({kind:'add'})}><Icon name="plus" size={14}/>新增员工</button></div>
         </header>
         <div className="workspace-panel-body">{!load.roster.items.length ? <DataState kind="empty" title="暂无员工" message="员工首次扫码建档后会出现在此处，也可以手动新增。" /> :
          <div className="admin-table-scroll" role="region" aria-label="员工名册表格" tabIndex={0}><table className="usage-table roster-table"><thead><tr><th scope="col">员工</th><th scope="col">所属部门</th><th scope="col">在职状态</th><th scope="col">身份核验</th><th scope="col">操作</th></tr></thead><tbody>
            {load.roster.items.map(emp=><tr key={emp.id}><td>{emp.name}</td><td>{emp.department}</td><td><StatusPill tone={emp.status === 'active' ? 'good' : 'neutral'}>{statusLabel(emp.status)}</StatusPill></td>
              <td><StatusPill tone={emp.verification_status === 'verified' ? 'good' : emp.verification_status === 'pending' ? 'warning' : 'neutral'}>
                {verificationLabel(emp.verification_status)}
              </StatusPill></td>
              <td><button type="button" className="table-action" aria-haspopup="dialog" disabled={!!editor} onClick={() => setDetailsId(emp.id)}>查看详情</button>
                <button className="table-action" disabled={!!editor || !load.roster.departments.some(d=>d.id !== emp.department_id)} onClick={()=>open({kind:'department',employee:emp})}>改部门</button>
                {['active','disabled','suspended'].includes(emp.status) && <button className="table-action" disabled={!!editor} onClick={()=>open({kind:'status',employee:emp})}>{emp.status === 'active' ? '停用' : '恢复'}</button>}</td></tr>)}
          </tbody></table></div>}
         {load.roster.total > api.PAGE_SIZE && <nav className="roster-pages" aria-label="名册分页"><button className="quiet-admin-button" disabled={!!editor || page===1} onClick={()=>refresh(page-1)}>上一页</button>
           <span>第 {page} / {Math.ceil(load.roster.total/api.PAGE_SIZE)} 页</span><button className="quiet-admin-button" disabled={!!editor || page*api.PAGE_SIZE>=load.roster.total} onClick={()=>refresh(page+1)}>下一页</button></nav>}
         </div>
       </section></>}
    {employeeDetails && <EmployeeDetails employee={employeeDetails} onClose={() => setDetailsId(null)} />}
  </>;
}
