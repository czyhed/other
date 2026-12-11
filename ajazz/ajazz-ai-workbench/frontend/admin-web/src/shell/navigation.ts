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
  adminAccounts: {path: '/settings/accounts', label: '系统管理'},
};
export type RouteKey = keyof typeof routes;

type Menu = {label: string; icon: IconName; routes: readonly [RouteKey, ...RouteKey[]]; superadminOnly?: true};
export const menus: readonly Menu[] = [
  {label: '平台概览', icon: 'activity', routes: ['operations']},
  {label: '用量详情', icon: 'grid', routes: ['usage']},
  {label: '调用日志', icon: 'file', routes: ['calls']},
  {label: '权限管理', icon: 'users', routes: ['employees']},
  {label: '模型管理', icon: 'activity', routes: ['models']},
  {label: '网关治理', icon: 'network', routes: ['gateway']},
  {label: 'Skill 管理', icon: 'plus', routes: ['skills']},
  {label: '系统管理', icon: 'settings', routes: ['adminAccounts'], superadminOnly: true},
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
  const key = (path === '/settings' ? 'adminAccounts' : routeKeys.find(key => routes[key].path === path)) ?? 'operations';
  const employeeId = new URLSearchParams(query).get('employeeId')?.trim() || undefined;
  return {key, employeeId, hash};
}
