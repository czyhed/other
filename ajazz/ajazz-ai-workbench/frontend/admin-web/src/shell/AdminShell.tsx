import { Fragment, useCallback, useLayoutEffect, useRef, useState, type ComponentType } from 'react';
import type { FeaturePageProps } from './page';
import { Icon } from '@ajazz/ui';
import { DataState } from '../components/DataState';
import { EmployeesPage } from '../EmployeesPage';
import { AdminAccountsPage } from '../pages/AdminAccountsPage';
import { AuditPage } from '../pages/AuditPage';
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
const pages: Record<RouteKey, ComponentType<FeaturePageProps>> = {
  operations: OperationsPage,
  usage: UsagePage,
  calls: CallsPage,
  employees: EmployeesPage,
  models: ModelsPage,
  gateway: GatewayPage,
  skills: SkillsPage,
  settings: AdminAccountsPage,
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
  return signal && !signal.aborted && <Page csrf={session.csrf} isSuperadmin={session.isSuperadmin} canManageSkills={session.canManageSkills} expire={expirePage} signal={signal} employeeId={employeeId} hash={hash} />;
}

export function AdminShell({session, expire, logout, notice}: Props) {
  const {key, employeeId, hash} = useAdminRoute();
  const group = menus.find(menu => menu.route === key || menu.children?.some(child => child.route === key))!;
  const allowed = !group.superadminOnly || session.isSuperadmin;
  const audit = key === 'settings' && hash.split('?')[0] === '#/settings/audit';
  const Page = audit ? AuditPage : pages[key];
  const lastReport = useRef<Partial<Record<'operations' | 'usage', string>>>({});
  const overviewSnapshot = useRef<OverviewSnapshot | null>(null);
  useLayoutEffect(() => {
    if (key === 'operations' || key === 'usage') lastReport.current[key] = hash || routeHref(key);
  }, [key, hash]);
  const destination = (route: RouteKey) => {
    if (route === 'settings') return routeHref(route);
    if (route === key && hash) return hash;
    if (route === 'operations' || route === 'usage') return lastReport.current[route] ?? routeHref(route);
    return routeHref(route);
  };
  const stablePage = key === 'usage' || key === 'calls' || key === 'operations' || key === 'settings';
  const outlet = <PageOutlet key={stablePage ? key : hash} Page={Page} session={session} expire={expire} employeeId={employeeId} hash={hash} />;
  const visibleMenus = menus.filter(menu => !menu.superadminOnly || session.isSuperadmin);
  return <div className="admin-app">
    <aside className="admin-sidebar">
      <div className="admin-brand"><img src={mark} alt="" width="28" height="31" /><div><strong>AJAZZ</strong><span>AI 管理后台</span></div></div>
      <nav className="admin-nav" aria-label="管理后台导航">
        {visibleMenus.map(({route, icon, children}) =>
          <Fragment key={route}>
            {route === 'operations' && <span className="admin-nav-heading">运营</span>}
            {route === 'employees' && <span className="admin-nav-heading">管理</span>}
            {route === 'settings' && <span className="admin-nav-heading">系统</span>}
            <a className="admin-nav-item" href={destination(route)} aria-current={route === key ? 'page' : undefined}>
              <Icon name={icon} size={16} />{routes[route].label}
            </a>
            {children && <div className="admin-subnav" role="group" aria-label={`${routes[route].label}子导航`}>
              {children.map(child => <a key={child.route} href={destination(child.route)} aria-current={child.route === key ? 'page' : undefined}>
                <Icon name={child.icon} size={16} />{routes[child.route].label}
              </a>)}
            </div>}
          </Fragment>)}
      </nav>
      <div className="admin-account" aria-label="管理账户">
        <span><Icon name="lock" size={15} />{session.isSuperadmin ? '超级管理员' : '管理会话已验证'}</span>
        <button className="quiet-admin-button" type="button" onClick={() => void logout()}>退出登录</button>
      </div>
    </aside>
    <main className="admin-main">
      <header className="admin-topbar"><h1>{audit ? '平台审计' : routes[key].label}</h1></header>
      <div className="admin-content">
        {allowed && key === 'settings' && <p><a className="v3-btn" href={audit ? '#/settings' : '#/settings/audit'}>
          {audit ? '后台管理员' : '平台审计'}</a></p>}
        {notice && <p className="roster-feedback" role="alert">{notice}</p>}
        {!allowed ? <DataState kind="forbidden" message="此页面仅向超级管理员开放。你仍可使用其他业务菜单。" /> :
          key === 'usage' || key === 'calls' ? <WorkspaceLookups signal={session.signal} expire={expire}>{outlet}</WorkspaceLookups> :
          key === 'operations' ? <OverviewSnapshotContext.Provider value={overviewSnapshot}>{outlet}</OverviewSnapshotContext.Provider> : outlet}
      </div>
    </main>
  </div>;
}
