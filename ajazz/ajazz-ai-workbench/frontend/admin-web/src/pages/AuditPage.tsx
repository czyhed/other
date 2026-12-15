import {useEffect, useState} from 'react';
import {adminRequest, AdminError} from '../api/adminHttp';
import type {CallMetadata} from '../api/usage';
import {CallDetails} from './CallsPage';
import {DataState} from '../components/DataState';
import {V3Dialog, V3PanelHead, V3Table} from '../features/AdminV3';
import type {FeaturePageProps} from '../shell/page';

type Row = {id: number; category: string; action: string; actor_id: string; actor_role: string;
  resource_type: string; resource_id: string | null; ip: string | null; request_id: string | null;
  created_at: string; result: string; detail_json: {enterprise_id: string; actor_source: string; operation_id?: string; request_id?: string}};
type Page = {items: Row[]; total: number; through: number};
const labels: Record<string, string> = {model: '模型', model_call: '模型调用', completed: '已完成', failed: '失败',
  interrupted: '已中断', incomplete: '未完成', stopped: '已停止', 'pending-verification': '待核验', rejected: '拒绝', auth: '身份与授权', system: '系统', login: '登录', logout: '退出登录',
  login_failed: '登录失败', audit_list: '查询审计列表', audit_detail: '读取审计详情', application_start: '应用启动',
  superadmin: '超级管理员', admin: '管理员', employee: '员工', unknown: '未知', dingtalk: '钉钉', internal: '后台账号',
  attempt: '已发起', success: '成功', failure: '失败', create_admin_account: '创建管理员',
  set_admin_account_status: '更改账号状态', set_admin_account_dingtalk: '更改钉钉绑定',
  enable_admin_account: '启用管理员', disable_admin_account: '停用管理员', bind_admin_account_dingtalk: '绑定钉钉',
  unbind_admin_account_dingtalk: '解除钉钉绑定', reset_admin_account_credential: '重置管理员密码',
  admin_create_employee: '登记员工', admin_update_employee: '更新员工', admin_create_model_group: '创建模型组',
  admin_save_first_login_default: '更新首次登录授权', admin_save_department_model_access: '更新部门模型授权',
  admin_save_employee_model_access: '更新员工模型授权', admin_gateway_save_policy: '更新网关策略',
  admin_gateway_save_glossary: '更新网关词表', admin_gateway_test: '测试网关策略', admin_save_masking_settings: '更新脱敏配置',
  publish_skill: '发布 Skill', withdraw_skill: '下架 Skill'};
const label = (value: string) => Object.prototype.hasOwnProperty.call(labels, value) ? labels[value] : value;
const size = 25;

export function AuditPage({signal, expire}: FeaturePageProps) {
  const [query, setQuery] = useState<{page: number; through?: number}>({page: 1});
  const [selected, setSelected] = useState<number>();
  const [page, setPage] = useState<Page>();
  const [detail, setDetail] = useState<Row>();
  const [failure, setFailure] = useState<'forbidden' | 'unavailable'>();
  useEffect(() => {
    const controller = new AbortController();
    const pending = AbortSignal.any([signal, controller.signal]);
    setFailure(undefined); setDetail(undefined);
    if (!selected) setPage(undefined);
    const params = new URLSearchParams({page: String(query.page), page_size: String(size)});
    if (query.through !== undefined) params.set('through', String(query.through));
    adminRequest(selected ? `audit/${selected}` : `audit?${params}`, {signal: pending})
      .then(response => response.json()).then(data => {
        if (!pending.aborted) {if (selected) setDetail(data); else setPage(data);}
      }).catch(error => {
        if (pending.aborted) return;
        if (error instanceof AdminError && error.status === 401) expire();
        else setFailure(error instanceof AdminError && error.status === 403 ? 'forbidden' : 'unavailable');
      });
    return () => controller.abort();
  }, [signal, expire, query, selected]);
  const state = <DataState kind={failure ?? 'loading'} retry={failure === 'unavailable' ? () => setQuery({...query}) : undefined} />;
  return <div className="admin-v3 v3-view"><section className="v3-card">
    <V3PanelHead id="audit-title" title="审计记录" icon="file" note={page && `共 ${page.total} 条`}
      action={<button className="v3-btn" onClick={() => setQuery({page: 1})}>刷新</button>} />
    {(!selected && failure) || !page ? state : <>
      <V3Table label="平台审计记录" columns={['时间', '类别', '操作', '操作者', '结果', '详情']} empty={!page.items.length ? '暂无审计记录' : undefined}>
        {page.items.map(row => <tr key={row.id}><td>{new Date(row.created_at).toLocaleString()}</td>
          <td>{label(row.category)}</td><th scope="row">{label(row.action)}</th>
          <td>{row.actor_role === 'unknown' || row.actor_role === 'system' ? label(row.actor_id) : row.actor_id} · {label(row.actor_role)}</td><td>{label(row.result)}</td>
          <td><button className="v3-btn" onClick={() => setSelected(row.id)}>查看详情</button></td></tr>)}
      </V3Table>
      {page.total > size && <div className="v3-panel-content v3-dialog-actions">
        <button className="v3-btn" disabled={query.page === 1} onClick={() => setQuery({page: query.page-1, through: page.through})}>上一页</button>
        <span>第 {query.page} 页</span><button className="v3-btn" disabled={query.page*size >= page.total}
          onClick={() => setQuery({page: query.page+1, through: page.through})}>下一页</button></div>}
    </>}
    </section>{selected && <V3Dialog title="审计详情" scrollBody onClose={() => setSelected(undefined)}>{detail ? <><dl>
      {Object.entries({'企业': detail.detail_json.enterprise_id, '身份来源': label(detail.detail_json.actor_source),
        '操作者': detail.actor_role === 'unknown' || detail.actor_role === 'system' ? label(detail.actor_id) : detail.actor_id, '资源类型': detail.resource_type, '资源 ID': detail.resource_id,
        '来源 IP': detail.ip, '请求 ID': detail.request_id, ...(detail.detail_json.operation_id ? {'操作 ID': detail.detail_json.operation_id} : {})}).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value ?? '未知'}</dd></div>)}
    </dl>{detail.category === 'model' && (detail.request_id && detail.request_id === detail.detail_json.request_id
      ? <LinkedCall key={detail.id} id={detail.id} signal={signal} expire={expire} />
      : <p>未知关联请求</p>)}</> : state}</V3Dialog>}</div>;
}


function LinkedCall({id, signal, expire}: Pick<FeaturePageProps, 'signal' | 'expire'> & {id: number}) {
  const [attempt, setAttempt] = useState(0);
  const [call, setCall] = useState<CallMetadata>();
  const [failure, setFailure] = useState<'empty' | 'forbidden' | 'unavailable'>();
  useEffect(() => {
    if (!attempt) return;
    const controller = new AbortController();
    const pending = AbortSignal.any([signal, controller.signal]);
    setFailure(undefined);
    adminRequest(`audit/${id}/call`, {signal: pending}).then(response => response.json()).then(data => {
      if (!pending.aborted) setCall(data);
    }).catch(error => {
      if (pending.aborted) return;
      if (error instanceof AdminError && error.status === 401) expire();
      else if (error instanceof AdminError && error.status === 404) setFailure('empty');
      else setFailure(error instanceof AdminError && error.status === 403 ? 'forbidden' : 'unavailable');
    });
    return () => controller.abort();
  }, [id, signal, expire, attempt]);
  const open = () => setAttempt(value => value + 1);
  if (!attempt) return <button className="v3-btn" onClick={open}>查看 AI 调用记录</button>;
  if (call) return <section><h3>AI 调用记录</h3><CallDetails row={call} /></section>;
  return <DataState kind={failure ?? 'loading'} title={failure === 'empty' ? '暂无关联的在线调用记录' : undefined}
    retry={failure === 'empty' || failure === 'unavailable' ? open : undefined} />;
}
