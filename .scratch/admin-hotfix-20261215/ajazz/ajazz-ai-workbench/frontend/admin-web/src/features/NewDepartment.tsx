import {useRef, useState, type FormEvent} from 'react';
import {Icon} from '@ajazz/ui';
import {AdminError, createLocalDepartment} from '../rosterApi';
import type {FeaturePageProps} from '../shell/page';
import {V3Dialog} from './AdminV3';

export function NewDepartment({csrf, signal, expire, onCreated}: Pick<FeaturePageProps, 'csrf' | 'signal' | 'expire'> & {
  onCreated: (name: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || signal.aborted) return;
    const name = String(new FormData(event.currentTarget).get('departmentName') ?? '').trim();
    if (!name) {setError('请输入部门名称。'); return;}
    if (name === '待分配') {setError('「待分配」是系统预留名称，请更换名称。'); return;}
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      const created = await createLocalDepartment(name, csrf, signal);
      if (signal.aborted) return;
      setOpen(false);
      onCreated(created.name);
    } catch (failure) {
      if (signal.aborted) return;
      const status = failure instanceof AdminError ? failure.status : undefined;
      if (status === 401) expire();
      else if (status === 409) setError('已存在同名本地部门，请更换名称。');
      else if (status === 422) setError('部门名称无效，请检查后重试。');
      else if (status === 403) setError('无法创建部门，请检查登录状态和权限。');
      else setError('未能确认创建结果，请刷新部门列表后核对。');
    } finally {
      pending.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }
  return <>
    <button type="button" className="v3-btn" onClick={() => {setError(''); setOpen(true);}}>
      <Icon name="plus" size={14} />新建本地部门
    </button>
    {open && <V3Dialog title="新建本地部门" busy={busy} onClose={() => setOpen(false)}>
      <form className="v3-form" onSubmit={save}>
        <label>部门名称<input className="v3-field" name="departmentName" required maxLength={128} disabled={busy} /></label>
        <p>本地部门不会同步到钉钉，也不会改变现有员工归属或模型授权。</p>
        <p>新员工或「待分配」员工扫码时，系统按核验到的钉钉部门 ID 确定归属。钉钉部门可能与本地部门同名，两者不会自动合并。</p>
        <p>请在「权限管理 → 员工名册 → 改部门」手动分配员工。再次扫码时，员工会保留手动指定的部门。</p>
        {error && <p className="v3-warning" role="alert">{error}</p>}
        <div className="v3-dialog-actions">
          <button type="button" className="v3-btn" disabled={busy} onClick={() => setOpen(false)}>取消</button>
          <button className="v3-btn v3-btn-primary" disabled={busy}>{busy ? '正在创建…' : '创建部门'}</button>
        </div>
      </form>
    </V3Dialog>}
  </>;
}
