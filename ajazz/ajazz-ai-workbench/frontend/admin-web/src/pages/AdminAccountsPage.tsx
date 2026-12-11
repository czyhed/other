import {useState} from 'react';
import {Icon} from '@ajazz/ui';
import {V3Dialog, V3PanelHead, V3Table} from '../features/AdminV3';

export function AdminAccountsPage() {
  const [adding, setAdding] = useState(false);
  return <div className="admin-v3 v3-view">
    <section className="v3-card" aria-labelledby="admin-title">
      <V3PanelHead id="admin-title" title="管理员" icon="users" action={<button type="button" className="v3-btn v3-btn-primary"
        onClick={() => setAdding(true)}><Icon name="plus" size={14} />新建管理员</button>} />
      <V3Table label="管理员名单" columns={['员工', '部门', '角色', '菜单权限', '添加时间']}
        empty="后台账号管理尚未接入，管理员名单暂不可用。" />
    </section>
    <p className="v3-terms">管理员使用已有员工账号。现有管理员的登录权限不受影响。</p>
    {adding && <V3Dialog title="新建管理员" onClose={() => setAdding(false)}>
      <div className="v3-form">
        <label>选择员工<input className="v3-field" type="search" placeholder="搜索姓名或工号" disabled /></label>
        <p className="v3-terms">后台账号管理尚未接入，暂不可添加管理员。</p>
        <div className="v3-dialog-actions"><button type="button" className="v3-btn v3-btn-primary" disabled>添加管理员</button></div>
      </div>
    </V3Dialog>}
  </div>;
}
