import { useSyncExternalStore } from 'react';
import type { IconName } from '@ajazz/ui';

export const routes = {
  operations: {path: '/overview', label: '平台概览'},
  usage: {path: '/overview/usage', label: '用量详情'},
  calls: {path: '/overview/calls', label: '调用日志'},
  employees: {path: '/employees', label: '权限管理'},
  models: {path: '/models', label: '模型管理'},
  gateway: {path: '/gateway', label: '网关治理'},
  skills: {path: '/skills', label: 'Skill 管理'},
  settings: {path: '/settings', label: '系统设置'},
};
export type RouteKey = keyof typeof routes;

type MenuLink = {route: RouteKey; icon: IconName};
type Menu = MenuLink & {children?: readonly MenuLink[]; superadminOnly?: true};
export const menus: readonly Menu[] = [
  {route: 'operations', icon: 'activity', children: [{route: 'usage', icon: 'chart'}, {route: 'calls', icon: 'file'}]},
  {route: 'employees', icon: 'users'},
  {route: 'models', icon: 'activity'},
  {route: 'gateway', icon: 'network'},
  {route: 'skills', icon: 'plus'},
  {route: 'settings', icon: 'settings', superadminOnly: true},
];

const routeKeys = Object.keys(routes) as RouteKey[];
type RouteQuery = {employeeId?: string};

/** Use the same hash address for ordinary navigation and links from employee details. */
export function routeHref(key: RouteKey, {employeeId}: RouteQuery = {}) {
  const id = employeeId?.trim();
  return `#${routes[key].path}${id ? `?${new URLSearchParams({employeeId: id})}` : ''}`;
}

function subscribe(listener: () => void) {
  window.addEventListener('hashchange', listener);
  return () => window.removeEventListener('hashchange', listener);
}
const readHash = () => window.location.hash;

export function useAdminRoute() {
  const hash = useSyncExternalStore(subscribe, readHash);
  const [path, query] = hash.slice(1).split(/\?(.*)/s, 2);
  const key = (path === '/settings/accounts' || path === '/settings/audit') ? 'settings' : routeKeys.find(key => routes[key].path === path) ?? 'operations';
  const employeeId = new URLSearchParams(query).get('employeeId')?.trim() || undefined;
  return {key, employeeId, hash};
}
