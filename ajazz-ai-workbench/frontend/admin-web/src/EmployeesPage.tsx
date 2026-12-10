import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Icon, StatusPill } from '@ajazz/ui';
import * as api from './rosterApi';
import type { AdminAuth } from './useAdminSession';

function StateCard({title, message, retry}: {title: string; message?: string; retry?: () => void}) {
  return <section className="admin-card roster-state"><h3 role="status">{title}</h3>{message && <p>{message}</p>}
    {retry && <button className="quiet-admin-button" onClick={retry}>重试</button>}</section>;
}
const field = (data: FormData, name: string) => String(data.get(name) ?? '').trim();
export function EmployeesPage({auth}: {auth: AdminAuth}) {
  const {session} = auth;
  const submitLogin = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault(); const data = new FormData(e.currentTarget);
    void auth.login(field(data,'username'), String(data.get('password') ?? ''));
  };
  return <div className="admin-content roster-content">
    <div className="section-page-heading"><div><span className="admin-kicker">Personnel directory</span><h2>员工名册</h2>
      <p>预登记和首次扫码按本企业钉钉稳定标识匹配，不按姓名合并档案。管理员可维护部门和在职状态，不能手动核验身份或授予管理员、模型权限。</p></div></div>
    {session.kind === 'ready' ? <Roster csrf={session.csrf} expire={auth.expire} /> :
     session.kind === 'guest' ? <form className="admin-card roster-form" onSubmit={submitLogin} autoComplete="off">
       <h3>管理员登录</h3><p>请使用独立的后台账号。员工工作台的登录状态不能用于管理名册。</p>
       <label>管理员账号<input name="username" required autoCapitalize="none" spellCheck={false} /></label>
       <label>密码<input name="password" type="password" required /></label>
       <button className="solid-admin-button" type="submit">登录</button>
     </form> : session.kind === 'checking' ? <StateCard title="正在校验管理会话…" /> :
     session.kind === 'loggingIn' ? <StateCard title="正在登录…" /> :
     session.kind === 'loggingOut' ? <StateCard title="正在退出登录…" /> :
     session.kind === 'unconfigured' ? <StateCard title="管理员登录未配置" message="请联系部署方配置管理账号后重试。" retry={auth.recheck} /> :
     session.kind === 'forbidden' ? <StateCard title="无权限访问管理后台" message="请联系管理员确认账号与管理范围。" retry={auth.recheck} /> :
     <StateCard title="管理服务暂不可用" message="未能确认管理会话，请稍后重试。" retry={auth.recheck} />}
  </div>;
}

type Editor = {kind:'add'} | {kind:'department'|'status'; employee:api.Employee};
type Load = {kind:'loading'|'failed'|'forbidden'|'unconfigured'} | {kind:'ready'; roster:api.Roster};
const statusLabel = (s:string) => ({active:'在职', disabled:'已停用', suspended:'已挂起'})[s] ?? '未知状态';
function Roster({csrf, expire}: {csrf:string; expire:()=>void}) {
  const [page, setPage] = useState(1);
  const [generation, setGeneration] = useState(0);
  const [load, setLoad] = useState<Load>({kind:'loading'});
  const [editor, setEditor] = useState<Editor | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [formError, setFormError] = useState('');
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    api.loadRoster(page, controller.signal).then(roster => {
      if (controller.signal.aborted) return;
      const last = Math.max(1, Math.ceil(roster.total/api.PAGE_SIZE));
      if (page > last) setPage(last); else setLoad({kind:'ready', roster});
    }).catch(error => {
      if (controller.signal.aborted) return;
      if (error instanceof api.AdminError && error.status === 401) expire();
      else setLoad({kind: error instanceof api.AdminError && error.status === 403 ? 'forbidden' :
        error instanceof api.AdminError && error.unconfigured ? 'unconfigured' : 'failed'});
    });
    return () => controller.abort();
  }, [page, generation, expire]);
  const refresh = (next = page) => {
    setLoad({kind:'loading'}); setEditor(null); setFormError(''); setPage(next); setGeneration(n=>n+1);
  };
  const open = (next: Editor) => {setNotice(''); setFormError(''); setEditor(next);};
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!editor || busy) return;
    const data = new FormData(e.currentTarget); setFormError('');
    if (editor.kind === 'add' && (!field(data,'name') || !field(data,'stable_user_id'))) { setFormError('请输入姓名和可核对的稳定身份。'); return; }
    const dep = field(data,'department_id');
    if (editor.kind === 'department' && (!dep || dep === editor.employee.department_id)) {setFormError('请选择不同的目标部门。'); return;}
    setBusy(true);
    try {
      let message: string;
      if (editor.kind === 'add') {
        const created = await api.addEmployee({stable_user_id:field(data,'stable_user_id'), name:field(data,'name'), ...(dep && {department_id:dep})},csrf);
        message = created ? '已预登记。需员工本人扫码，核验本企业身份后才能使用工作台。' : '此身份已存在，原档案未更改。请在名册中编辑。';
      } else if (editor.kind === 'department') {
        await api.updateEmployee(editor.employee.id, {department_id:dep}, csrf); message = '部门已更新。';
      } else {
        const status = editor.employee.status === 'active' ? 'disabled' : 'active';
        await api.updateEmployee(editor.employee.id, {status}, csrf); message = status === 'disabled' ? '员工已停用。' : '员工已恢复。';
      }
      if (mounted.current) {setNotice(message); refresh(editor.kind === 'add' ? 1 : page);}
    } catch (error) {
      if (!mounted.current) return;
      if (error instanceof api.AdminError && error.status === 401) {expire(); return;}
      if (error instanceof api.AdminError && (error.status === 403 || error.unconfigured)) {
        setEditor(null); setNotice(''); setLoad({kind:error.unconfigured?'unconfigured':'forbidden'});
      } else if (error instanceof api.AdminError && [400,409,422].includes(error.status)) {
        setFormError('未能保存。请核对本企业钉钉稳定身份和部门后重试。');
      } else {
        setNotice('提交结果未确认，请先刷新名册再决定是否重试。'); refresh();
      }
    } finally { if (mounted.current) setBusy(false); }
  }
  return <>
    {notice && <p className="roster-feedback" role="status">{notice}</p>}
    {load.kind === 'loading' ? <StateCard title="正在加载名册…" /> :
     load.kind === 'failed' ? <StateCard title="无法加载员工名册" message="服务暂不可用或返回了无效数据；未展示旧名册。" retry={()=>refresh()} /> :
     load.kind === 'unconfigured' ? <StateCard title="人员管理未配置" retry={()=>refresh()} /> :
     load.kind === 'forbidden' ? <StateCard title="无权限执行此名册操作" message="请确认账号的名册权限及部门范围，再重新加载。" retry={()=>refresh()} /> :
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
       <section className="admin-card roster-card"><div className="roster-toolbar"><div><span className="card-kicker">Employee records</span><h3>可管理的员工 · {load.roster.total} 人</h3></div>
         <div className="card-actions"><button className="quiet-admin-button" disabled={!!editor} onClick={()=>{setNotice('');refresh();}}>刷新名册</button>
           <button className="solid-admin-button" disabled={!!editor} onClick={()=>open({kind:'add'})}><Icon name="plus" size={14}/>新增员工</button></div></div>
         {!load.roster.items.length ? <p className="roster-empty">暂无员工。员工首次扫码建档后会出现在此处，也可以手动新增。</p> :
          <div className="roster-scroll"><table className="usage-table roster-table"><thead><tr><th>员工</th><th>所属部门</th><th>在职状态</th><th>身份核验</th><th>操作</th></tr></thead><tbody>
            {load.roster.items.map(emp=><tr key={emp.id}><td>{emp.name}</td><td>{emp.department}</td><td><StatusPill tone={emp.status === 'active' ? 'good' : 'neutral'}>{statusLabel(emp.status)}</StatusPill></td>
              <td><StatusPill tone={emp.verification_status === 'verified' ? 'good' : emp.verification_status === 'pending' ? 'warning' : 'neutral'}>
                {emp.verification_status === 'verified' ? '已核验' : emp.verification_status === 'pending' ? '待扫码核验' : '核验状态未知'}
              </StatusPill></td>
              <td><button className="table-action" disabled={!!editor || !load.roster.departments.some(d=>d.id !== emp.department_id)} onClick={()=>open({kind:'department',employee:emp})}>改部门</button>
                {['active','disabled','suspended'].includes(emp.status) && <button className="table-action" disabled={!!editor} onClick={()=>open({kind:'status',employee:emp})}>{emp.status === 'active' ? '停用' : '恢复'}</button>}</td></tr>)}
          </tbody></table></div>}
         {load.roster.total > api.PAGE_SIZE && <nav className="roster-pages" aria-label="名册分页"><button className="quiet-admin-button" disabled={!!editor || page===1} onClick={()=>refresh(page-1)}>上一页</button>
           <span>第 {page} / {Math.ceil(load.roster.total/api.PAGE_SIZE)} 页</span><button className="quiet-admin-button" disabled={!!editor || page*api.PAGE_SIZE>=load.roster.total} onClick={()=>refresh(page+1)}>下一页</button></nav>}
       </section></>}
  </>;
}
