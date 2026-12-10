import { useEffect, useState } from "react";
import { EmployeesPage } from "./EmployeesPage";
import { useAdminSession } from "./useAdminSession";
import { createApiClient } from "@ajazz/api-client";
import type { AdminBootstrap, ConnectionState } from "@ajazz/contracts";
import { BrandMark, Icon, PageNotice, StatusPill, type IconName } from "@ajazz/ui";

const api = createApiClient("");
type Page = "overview" | "gateway" | "usage" | "employees" | "audit";

const nav: Array<{ page: Page; label: string; icon: IconName; group: string }> = [
  { page: "overview", label: "总览", icon: "chart", group: "运营" },
  { page: "gateway", label: "网关治理", icon: "network", group: "治理" },
  { page: "usage", label: "用量与费用", icon: "activity", group: "治理" },
  { page: "employees", label: "员工名册", icon: "users", group: "组织" },
  { page: "audit", label: "权限与审计", icon: "shield", group: "组织" },
];

const usage = [
  { day: "周一", value: 61 },
  { day: "周二", value: 84 },
  { day: "周三", value: 73 },
  { day: "周四", value: 112 },
  { day: "周五", value: 98 },
  { day: "周六", value: 42 },
  { day: "周日", value: 35 },
];

function App() {
  const [page, setPage] = useState<Page>("overview");
  const auth = useAdminSession();
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [bootstrap, setBootstrap] = useState<AdminBootstrap | null>(null);
  const [toast, setToast] = useState("");

  useEffect(() => {
    api.getAdminBootstrap().then((data) => { setBootstrap(data); setConnection("connected"); }).catch(() => setConnection("demo"));
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(""), 2800);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const current = nav.find((item) => item.page === page) ?? nav[0];
  const showToast = (message: string) => setToast(message);

  return <div className="admin-app">
    <aside className="admin-sidebar">
      <div className="admin-brand"><BrandMark label="AJAZZ" subtitle="platform control" /><span className="admin-version">internal</span></div>
      <div className="admin-identity"><Icon name="shield" size={22} /><div><strong>管理后台</strong><span>{auth.session.kind === 'ready' ? '管理会话已验证' : '独立管理员会话'}</span></div></div>
      <nav className="admin-nav" aria-label="管理后台导航">
        {(["运营", "治理", "组织"] as const).map((group) => <div className="nav-group" key={group}><span className="nav-group-label">{group}</span>{nav.filter((item) => item.group === group).map((item) => <button key={item.page} className={`admin-nav-item ${page === item.page ? "active" : ""}`} onClick={() => setPage(item.page)}><Icon name={item.icon} size={17} /><span>{item.label}</span>{item.page === "gateway" ? <i className="nav-indicator" /> : null}</button>)}</div>)}
      </nav>
      <div className="admin-sidebar-bottom"><div className="admin-connection"><span className={`connection-led ${connection === "connected" ? "good" : ""}`} /><div><strong>{connection === "connected" ? "控制面在线" : "演示模式"}</strong><span>{bootstrap?.gateway_contract_version ?? "gateway.v1"}</span></div><button onClick={() => showToast("正在刷新连接状态")} aria-label="刷新连接状态"><Icon name="refresh" size={14} /></button></div><span className="admin-safety"><Icon name="lock" size={13} />管理员会话与工作台隔离</span></div>
    </aside>
    <main className="admin-main">
      <header className="admin-topbar"><div><span className="admin-breadcrumb">AI 平台 / {current.label}</span><h1>{current.label}</h1></div><div className="admin-top-actions"><button className="admin-icon-button" onClick={() => showToast("通知中心暂未接入")} aria-label="通知"><Icon name="activity" size={17} /></button>{auth.session.kind === 'ready' ? <button className="quiet-admin-button" onClick={() => void auth.logout()}>退出登录</button> : page !== 'employees' && <button className="quiet-admin-button" onClick={() => setPage('employees')}>管理登录</button>}</div></header>
      {auth.notice && <p className="roster-feedback session-feedback" role="alert">{auth.notice}</p>}
      {page === "overview" ? <OverviewPage showToast={showToast} /> : null}
      {page === "gateway" ? <GatewayPage showToast={showToast} /> : null}
      {page === "usage" ? <UsagePage /> : null}
      {page === "employees" ? <EmployeesPage auth={auth} /> : null}
      {page === "audit" ? <AuditPage /> : null}
    </main>
    {toast ? <div className="admin-toast" role="status">{toast}</div> : null}
  </div>;
}

function OverviewPage({ showToast }: { showToast: (message: string) => void }) {
  return <div className="admin-content"><div className="overview-intro"><div><span className="admin-kicker">Friday, 28 November 2026</span><h2>平台运行在<br /><em>可解释的边界内。</em></h2><p>这里展示的是治理事实，不是聊天正文。所有费用与用量均来自 Magpie 返回的汇总结果。</p></div><div className="intro-actions"><button className="quiet-admin-button" onClick={() => showToast("已刷新汇总快照")}>刷新数据 <Icon name="refresh" size={14} /></button><button className="solid-admin-button" onClick={() => showToast("导出任务已创建，当前为演示状态")}>导出汇总 <Icon name="arrow" size={14} /></button></div></div><PageNotice tone="info">当前显示合成数据。正式接入后，管理员范围、模型目录和费用字段由服务端重新校验。</PageNotice><div className="filter-row"><label>时间范围<select defaultValue="7"><option value="7">最近 7 天</option><option value="30">最近 30 天</option><option value="90">最近 90 天</option></select></label><label>部门<select defaultValue="all"><option value="all">全部部门</option><option value="support">客服运营</option><option value="product">产品研发</option></select></label><label>模型<select defaultValue="all"><option value="all">全部模型</option><option value="a">enterprise-a</option></select></label></div><div className="metric-grid"><Metric label="调用次数" value="505" delta="+18.4%" note="较上一个周期" tone="blue" /><Metric label="总 Token" value="12.8M" delta="+9.2%" note="输入与输出合计" tone="violet" /><Metric label="费用" value="¥ 1,842" delta="+6.1%" note="Magpie 汇总结果" tone="green" /><Metric label="失败次数" value="7" delta="-41.7%" note="含待确认状态 2 条" tone="amber" /></div><div className="dashboard-grid"><section className="admin-card usage-card"><div className="card-heading"><div><span className="card-kicker">Calls / last 7 days</span><h3>调用量趋势</h3></div><span className="card-note">单一汇总序列 · 次</span></div><UsageChart /></section><section className="admin-card health-card"><div className="card-heading"><div><span className="card-kicker">Gateway posture</span><h3>网关状态</h3></div><StatusPill tone="good">在线</StatusPill></div><div className="health-block"><div className="health-ring"><span>99.8<small>%</small></span></div><div><strong>调用可用性</strong><p>最近 24 小时无配置漂移，模型路由版本 v12 已确认。</p></div></div><div className="health-list"><div><span>管理接口</span><StatusPill tone="good">正常</StatusPill></div><div><span>工作台调用</span><StatusPill tone="good">正常</StatusPill></div><div><span>脱敏配置</span><StatusPill tone="warning">待复核</StatusPill></div></div><button className="text-link" onClick={() => undefined}>查看网关治理 <Icon name="arrow" size={14} /></button></section></div><div className="dashboard-grid lower-grid"><section className="admin-card"><div className="card-heading"><div><span className="card-kicker">Recent changes</span><h3>最近配置变更</h3></div><button className="text-link" onClick={() => undefined}>查看全部 <Icon name="arrow" size={14} /></button></div><ChangeRow title="模型组 enterprise-a" detail="路由权重更新 · 陈敏" status="succeeded" time="12 分钟前" /><ChangeRow title="客服部门额度" detail="月度上限调整为 ¥ 8,000 · 陈敏" status="pending" time="37 分钟前" /><ChangeRow title="脱敏规则 v12" detail="预览完成，等待发布确认 · 王宁" status="failed" time="昨天 18:20" /></section><section className="admin-card scope-card"><div className="card-heading"><div><span className="card-kicker">Access boundary</span><h3>权限范围</h3></div><Icon name="shield" size={19} /></div><div className="scope-figure"><strong>全组织</strong><span>当前管理员可查看全部部门的聚合指标</span></div><div className="scope-tags"><span>管理员治理</span><span>模型与路由</span><span>汇总导出</span><span>审计查询</span></div><button className="text-link" onClick={() => undefined}>管理管理员范围 <Icon name="arrow" size={14} /></button></section></div></div>;
}

function Metric({ label, value, delta, note, tone }: { label: string; value: string; delta: string; note: string; tone: string }) {
  return <div className={`metric-card metric-${tone}`}><span>{label}</span><strong>{value}</strong><div><b>{delta}</b><small>{note}</small></div></div>;
}

function UsageChart() {
  const max = 120;
  const chartHeight = 142;
  return <div className="usage-chart"><div className="chart-y-axis"><span>120</span><span>80</span><span>40</span><span>0</span></div><div className="chart-plot"><div className="chart-grid-lines"><i /><i /><i /><i /></div><div className="chart-bars" role="img" aria-label="最近七天调用次数：周一 61，周二 84，周三 73，周四 112，周五 98，周六 42，周日 35。">{usage.map((item) => <div className="bar-column" key={item.day}><div className="bar-hit" title={`${item.day} ${item.value} 次`}><span className="bar-value">{item.value}</span><i style={{ height: `${(item.value / max) * chartHeight}px` }} /></div><span>{item.day}</span></div>)}</div></div><details className="chart-table"><summary>查看数据表</summary><table><caption>最近七天调用次数</caption><thead><tr><th>日期</th><th>调用次数</th></tr></thead><tbody>{usage.map((item) => <tr key={item.day}><td>{item.day}</td><td>{item.value}</td></tr>)}</tbody></table></details></div>;
}

function ChangeRow({ title, detail, status, time }: { title: string; detail: string; status: "succeeded" | "pending" | "failed"; time: string }) {
  const tone = status === "succeeded" ? "good" : status === "pending" ? "warning" : "critical";
  const label = status === "succeeded" ? "已生效" : status === "pending" ? "待确认" : "失败";
  return <div className="change-row"><span className={`change-icon ${tone}`}><Icon name={status === "succeeded" ? "check" : status === "pending" ? "activity" : "x"} size={14} /></span><div><strong>{title}</strong><span>{detail}</span></div><StatusPill tone={tone}>{label}</StatusPill><time>{time}</time></div>;
}

function GatewayPage({ showToast }: { showToast: (message: string) => void }) {
  return <div className="admin-content"><div className="section-page-heading"><div><span className="admin-kicker">Control plane</span><h2>网关治理</h2><p>管理模型目录、路由组、脱敏资源和工作台调用能力。配置变更必须保留服务端回执。</p></div><StatusPill tone="good">管理接口在线</StatusPill></div><PageNotice tone="warning">管理后台不参与员工模型调用实时链路。工作台只能注入调用适配器，不能使用管理凭据。</PageNotice><div className="governance-grid"><section className="admin-card governance-card"><div className="card-heading"><div><span className="card-kicker">Model catalog</span><h3>模型目录</h3></div><button className="quiet-admin-button" onClick={() => showToast("模型目录编辑入口已预留")}>编辑</button></div><div className="governance-row"><div><strong>enterprise-a</strong><span>文本 · 图片 · 流式</span></div><StatusPill tone="good">工作台可用</StatusPill></div><div className="governance-row"><div><strong>enterprise-b</strong><span>文本 · 仅管理员测试</span></div><StatusPill tone="neutral">未发布</StatusPill></div></section><section className="admin-card governance-card"><div className="card-heading"><div><span className="card-kicker">Routing group</span><h3>路由与模型组</h3></div><button className="quiet-admin-button" onClick={() => showToast("路由编辑入口已预留")}>编辑</button></div><div className="route-line"><span className="route-bar blue" /><div><strong>客服默认组</strong><span>enterprise-a · 权重 100%</span></div><StatusPill tone="good">v12</StatusPill></div><div className="route-line"><span className="route-bar amber" /><div><strong>研发试验组</strong><span>enterprise-b · 权重 0%</span></div><StatusPill tone="warning">暂停</StatusPill></div></section></div><section className="admin-card resource-card"><div className="card-heading"><div><span className="card-kicker">Redaction assets</span><h3>术语表与脱敏规则</h3></div><div className="card-actions"><StatusPill tone="warning">待复核</StatusPill><button className="solid-admin-button" onClick={() => showToast("脱敏预览使用合成内容")}>预览脱敏</button></div></div><div className="resource-grid"><div><span className="resource-number">2,481</span><small>已加载术语</small></div><div><span className="resource-number">38</span><small>替换规则</small></div><div><span className="resource-number">v12</span><small>当前版本</small></div><div><span className="resource-number">昨天</span><small>最近发布</small></div></div><div className="resource-foot"><span>不保存聊天正文和原始供应商负载</span><button className="text-link" onClick={() => showToast("规则详情页面已预留")}>查看规则 <Icon name="arrow" size={14} /></button></div></section></div>;
}

function UsagePage() {
  return <div className="admin-content"><div className="section-page-heading"><div><span className="admin-kicker">Aggregated facts</span><h2>用量与费用</h2><p>只展示 Magpie 返回的聚合指标。查询失败不会被转换为零。</p></div><button className="solid-admin-button">导出汇总 <Icon name="arrow" size={14} /></button></div><div className="filter-row admin-filter"><label>时间范围<select defaultValue="30"><option value="7">最近 7 天</option><option value="30">最近 30 天</option><option value="90">最近 90 天</option></select></label><label>部门<select defaultValue="all"><option value="all">全部部门</option><option value="support">客服运营</option></select></label><button className="quiet-admin-button">刷新汇总 <Icon name="refresh" size={14} /></button></div><div className="admin-card wide-usage"><div className="card-heading"><div><span className="card-kicker">Daily snapshot</span><h3>部门与模型汇总</h3></div><StatusPill tone="good">数据已确认</StatusPill></div><table className="usage-table"><thead><tr><th>日期</th><th>部门</th><th>模型</th><th>调用次数</th><th>总 Token</th><th>费用</th><th>失败</th></tr></thead><tbody><tr><td>2026-11-28</td><td>客服运营</td><td>enterprise-a</td><td>112</td><td>2.8M</td><td>¥ 394</td><td>1</td></tr><tr><td>2026-11-28</td><td>产品研发</td><td>enterprise-a</td><td>84</td><td>3.1M</td><td>¥ 521</td><td>0</td></tr><tr><td>2026-11-27</td><td>客服运营</td><td>enterprise-a</td><td>98</td><td>2.2M</td><td>¥ 338</td><td>2</td></tr></tbody></table><div className="table-foot">汇总快照保留 1 年 · 审计记录保留 3 年 · 不包含员工姓名和聊天正文</div></div></div>;
}

function AuditPage() {
  return <div className="admin-content"><div className="section-page-heading"><div><span className="admin-kicker">Accountability</span><h2>权限与审计</h2><p>管理员状态、模块范围、配置变更和导出操作均需要服务端记录。</p></div><StatusPill tone="neutral">只读演示</StatusPill></div><div className="audit-layout"><section className="admin-card admin-scope"><div className="card-heading"><div><span className="card-kicker">Current administrator</span><h3>陈敏</h3></div><StatusPill tone="good">活跃</StatusPill></div><div className="scope-figure"><strong>全组织</strong><span>超级管理员 · 所有治理模块</span></div><div className="scope-tags"><span>管理员账号</span><span>员工名册</span><span>网关配置</span><span>用量导出</span><span>审计查询</span></div></section><section className="admin-card audit-card"><div className="card-heading"><div><span className="card-kicker">Audit trail</span><h3>最近审计记录</h3></div><button className="text-link">导出 <Icon name="arrow" size={14} /></button></div><AuditRow title="更新模型路由" actor="陈敏" time="12 分钟前" /><AuditRow title="调整客服运营额度" actor="陈敏" time="37 分钟前" /><AuditRow title="创建用量 CSV 导出" actor="王宁" time="昨天 18:20" /></section></div></div>;
}

function AuditRow({ title, actor, time }: { title: string; actor: string; time: string }) {
  return <div className="audit-row"><span className="audit-line" /><div><strong>{title}</strong><span>{actor} · {time}</span></div><Icon name="chevron" size={15} /></div>;
}

export default App;
