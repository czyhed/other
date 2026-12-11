import { Fragment, useCallback, useLayoutEffect, useRef, useState, type ComponentType } from 'react';
import type { FeaturePageProps } from './page';
import { Icon } from '@ajazz/ui';
import { DataState } from '../components/DataState';
import { EmployeesPage } from '../EmployeesPage';
import { AdminAccountsPage } from '../pages/AdminAccountsPage';
import { CallsPage } from '../pages/CallsPage';
import { GatewayPage } from '../pages/GatewayPage';
import { ModelsPage } from '../pages/ModelsPage';
import { OperationsPage, OverviewSnapshotContext, type OverviewSnapshot } from '../pages/OperationsPage';
import { SkillsPage } from '../pages/SkillsPage';
import { UsagePage } from '../pages/UsagePage';
import { WorkspaceLookups } from '../features/WorkspaceFilters';
import mark from '../pages/ajazz-mark.png';
import type { ReadyAdminSession } from '../useAdminSession';
import { menus, routeHref, routes, useAdminRoute, type RouteKey } from './navigation';

type Props = {session: ReadyAdminSession; expire: () => void; logout: () => Promise<void>; notice: string};
const v3Descriptions: Partial<Record<RouteKey, string>> = {
  models: '通过模型组为部门和员工分配可调用的模型。',
  gateway: '配置请求脱敏、术语拦截和网关运行策略。',
  skills: '维护 Skill，并统一下发到 AI 工作台。',
  adminAccounts: '从员工名单中指定后台管理员。',
};
const pages: Record<RouteKey, ComponentType<FeaturePageProps>> = {
  operations: OperationsPage,
  usage: UsagePage,
  calls: CallsPage,
  employees: EmployeesPage,
  models: ModelsPage,
  gateway: GatewayPage,
  skills: SkillsPage,
  adminAccounts: AdminAccountsPage,
};

function PageOutlet({Page, employeeId, session, expire, hash}: Pick<Props, 'session' | 'expire'> & {
  Page: ComponentType<FeaturePageProps>; employeeId: string | undefined; hash: string;
}) {
  const [signal, setSignal] = useState<AbortSignal>();
  useLayoutEffect(() => {
    const controller = new AbortController();
    setSignal(AbortSignal.any([controller.signal, session.signal]));
    return () => controller.abort();
  }, [session]);
  const expirePage = useCallback(() => {
    if (signal && !signal.aborted && location.hash === hash) expire();
  }, [signal, hash, expire]);
  return signal && !signal.aborted && <Page csrf={session.csrf} expire={expirePage} signal={signal} employeeId={employeeId} />;
}

export function AdminShell({session, expire, logout, notice}: Props) {
  const {key, employeeId, hash} = useAdminRoute();
  const group = menus.find(menu => menu.routes.includes(key))!;
  const allowed = !group.superadminOnly || session.isSuperadmin;
  const Page = pages[key];
  const lastReport = useRef<Partial<Record<'operations' | 'usage', string>>>({});
  const overviewSnapshot = useRef<OverviewSnapshot | null>(null);
  useLayoutEffect(() => {
    if (key === 'operations' || key === 'usage') lastReport.current[key] = hash || routeHref(key);
  }, [key, hash]);
  const destination = (route: RouteKey) => {
    if (route === key && hash) return hash;
    if (route === 'operations' || route === 'usage') return lastReport.current[route] ?? routeHref(route);
    return routeHref(route);
  };
  const outlet = <PageOutlet key={hash} Page={Page} session={session} expire={expire} employeeId={employeeId} hash={hash} />;
  const v3 = v3Descriptions[key];
  const visibleMenus = menus.filter(menu => !menu.superadminOnly || session.isSuperadmin);
  return <div className={`admin-app${v3 ? ' admin-app-v3' : ''}`}>
    <aside className="admin-sidebar">
      {v3 ? <div className="v3-brand">AI 管理后台<small>运营工作台</small></div> :
        <div className="admin-brand"><img src={mark} alt="" width="28" height="31" /><div><strong>AJAZZ</strong><span>AI 管理后台</span></div></div>}
      <nav className="admin-nav" aria-label="管理后台导航">
        {visibleMenus.map(menu =>
          <Fragment key={menu.routes[0]}>
            {menu.routes[0] === 'operations' && <span className="admin-nav-heading">运营</span>}
            {menu.routes[0] === 'employees' && <span className="admin-nav-heading">{v3 ? '平台管理' : '管理'}</span>}
            {v3 && menu.routes[0] === 'adminAccounts' && <span className="admin-nav-heading">系统</span>}
            <a className="admin-nav-item" href={destination(menu.routes[0])} aria-current={menu === group ? 'page' : undefined}>
              <Icon name={menu.icon} size={16} />{menu.label}
            </a>
          </Fragment>)}
      </nav>
      <div className="admin-account" aria-label="管理账户">
        <span><Icon name="lock" size={15} />{session.isSuperadmin ? '超级管理员' : '管理会话已验证'}</span>
        <button className="quiet-admin-button" type="button" onClick={() => void logout()}>退出登录</button>
      </div>
    </aside>
    <main className={`admin-main${v3 ? ` admin-main-v3 admin-main-v3-${key}` : ''}`}>
      {v3 && <nav aria-label="工作台导航" className="v3-mobile-nav">
        {visibleMenus.map(menu => <a key={menu.routes[0]} className="admin-nav-item" href={destination(menu.routes[0])}
          aria-current={menu === group ? 'page' : undefined}><Icon name={menu.icon} size={16} />{menu.label}</a>)}
        <button type="button" className="v3-btn" onClick={() => void logout()}>退出登录</button>
      </nav>}
      <header className="admin-topbar"><h1>{group.label}</h1>{v3 && <p>{v3}</p>}</header>
      <div className="admin-content">
        {notice && <p className="roster-feedback" role="alert">{notice}</p>}
        {group.label !== routes[key].label && <h2 className="admin-page-heading">{routes[key].label}</h2>}
        {!allowed ? <DataState kind="forbidden" message="此页面仅向超级管理员开放。你仍可使用其他业务菜单。" /> :
          key === 'usage' || key === 'calls' ? <WorkspaceLookups signal={session.signal} expire={expire}>{outlet}</WorkspaceLookups> :
          key === 'operations' ? <OverviewSnapshotContext.Provider value={overviewSnapshot}>{outlet}</OverviewSnapshotContext.Provider> : outlet}
      </div>
    </main>
  </div>;
}
