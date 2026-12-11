import { adminRequest } from './adminHttp';

export type CatalogModel = {
  id: string;
  display_name: string;
  capabilities: {text: boolean; image: boolean; streaming: boolean};
};
export type ModelCatalog = {items: CatalogModel[]; writes_enabled: boolean};
export type AccessKind = 'department' | 'employee';
export type ModelGroup = {id: string; name: string; model_ids: string[]};
export type ModelAccessDraft = string[] | null | {modelGroupId: string};

export const inactiveReasons = {
  employee_disabled: '员工已停用',
  employee_unverified: '员工尚未核验',
  department_rule_unavailable: '没有可用的部门规则',
  not_in_department: '超出当前部门上限',
  not_in_catalog: '模型不在当前目录中',
  legacy_grant_missing: '现行旧版授权未包含此模型',
};

type InactiveModel = {model_id: string; reason: keyof typeof inactiveReasons};
type AccessView = {
  department_id: string;
  revision: number;
  model_group_id: string | null;
  effective_model_ids: string[];
  inactive_models: InactiveModel[];
};
type DepartmentAccess = AccessView & {kind: 'department'; configured_model_ids: string[]};
type EmployeeAccess = AccessView & {
  kind: 'employee';
  employee_id: string;
  enterprise_default_model_ids: string[];
  department_model_ids: string[];
} & ({mode: 'default'; configured_model_ids: null} | {mode: 'custom' | 'group'; configured_model_ids: string[]});
export type ModelAccess = DepartmentAccess | EmployeeAccess;

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const modelId = (value: unknown): value is string => typeof value === 'string' && value.length > 0;

function catalogModel(value: unknown): value is CatalogModel {
  if (!record(value) || !modelId(value.id) || typeof value.display_name !== 'string' ||
      !record(value.capabilities)) return false;
  const {text, image, streaming} = value.capabilities;
  return typeof text === 'boolean' && typeof image === 'boolean' && typeof streaming === 'boolean';
}

export async function loadModelCatalog(signal: AbortSignal): Promise<ModelCatalog> {
  const response = await adminRequest('models', {signal});
  const data: unknown = await response.json();
  if (!record(data) || typeof data.writes_enabled !== 'boolean' || !Array.isArray(data.items) ||
      !data.items.every(catalogModel) || new Set(data.items.map(model => model.id)).size !== data.items.length) {
    throw new Error('Invalid model catalog response');
  }
  return {items: data.items, writes_enabled: data.writes_enabled};
}

const modelIds = (value: unknown): value is string[] => Array.isArray(value) && value.every(modelId);

const modelGroup = (value: unknown): value is ModelGroup => record(value) && modelId(value.id) &&
  typeof value.name === 'string' && value.name.trim().length > 0 && modelIds(value.model_ids);

export async function loadModelGroups(signal: AbortSignal): Promise<ModelGroup[]> {
  const response = await adminRequest('model-groups', {signal});
  const data: unknown = await response.json();
  if (!record(data) || !Array.isArray(data.items) || !data.items.every(modelGroup)) {
    throw new Error('Invalid model group list');
  }
  return data.items;
}

export async function createModelGroup(name: string, model_ids: string[], csrf: string, signal: AbortSignal) {
  const response = await adminRequest('model-groups', {method: 'POST', body: {name, model_ids}, csrf, signal});
  const data: unknown = await response.json();
  if (response.status !== 201 || !modelGroup(data)) throw new Error('Invalid model group response');
  return data;
}
const inactiveModel = (value: unknown): value is InactiveModel =>
  record(value) && modelId(value.model_id) && typeof value.reason === 'string' && Object.hasOwn(inactiveReasons, value.reason);

const accessPath = (kind: AccessKind, id: string) =>
  `${kind === 'employee' ? 'employees' : 'departments'}/${encodeURIComponent(id)}/model-access`;

function decodeAccess(data: unknown, kind: AccessKind, id: string): ModelAccess {
  if (record(data) && typeof data.department_id === 'string' && data.department_id &&
      typeof data.revision === 'number' && Number.isSafeInteger(data.revision) && data.revision >= 0 &&
      (data.model_group_id == null || modelId(data.model_group_id)) && modelIds(data.effective_model_ids) &&
      Array.isArray(data.inactive_models) && data.inactive_models.every(inactiveModel)) {
    const view = {
      department_id: data.department_id, revision: data.revision, model_group_id: data.model_group_id ?? null,
      effective_model_ids: data.effective_model_ids, inactive_models: data.inactive_models,
    };
    const configured = data.configured_model_ids;
    if (kind === 'department' && data.department_id === id && modelIds(configured)) {
      return {...view, kind, configured_model_ids: configured};
    }
    if (kind === 'employee' && data.employee_id === id && modelIds(data.enterprise_default_model_ids) &&
        modelIds(data.department_model_ids)) {
      const employee = {...view, kind, employee_id: id, enterprise_default_model_ids: data.enterprise_default_model_ids,
        department_model_ids: data.department_model_ids};
      if (data.mode === 'default' && configured === null && !view.model_group_id) {
        return {...employee, mode: 'default', configured_model_ids: null};
      }
      if ((data.mode === 'custom' && !view.model_group_id || data.mode === 'group' && view.model_group_id) && modelIds(configured)) {
        return {...employee, mode: data.mode, configured_model_ids: configured};
      }
    }
  }
  throw new Error('Invalid model access response');
}

export async function loadModelAccess(kind: AccessKind, id: string, signal: AbortSignal): Promise<ModelAccess> {
  const response = await adminRequest(accessPath(kind, id), {signal});
  return decodeAccess(await response.json(), kind, id);
}

export async function saveModelAccess(access: ModelAccess, draft: ModelAccessDraft, csrf: string, signal: AbortSignal) {
  const expected_revision = access.revision;
  let body: object;
  let id: string;
  if (access.kind === 'employee') {
    id = access.employee_id;
    const context = {expected_revision, expected_department_id: access.department_id};
    if (draft === null) body = {...context, mode: 'default'};
    else if (Array.isArray(draft)) body = {...context, mode: 'custom', model_ids: draft};
    else body = {...context, mode: 'group', model_group_id: draft.modelGroupId};
  } else {
    if (draft === null) throw new Error('Department authorization requires models or a group');
    id = access.department_id;
    body = Array.isArray(draft) ? {expected_revision, model_ids: draft} :
      {expected_revision, model_group_id: draft.modelGroupId};
  }
  const response = await adminRequest(accessPath(access.kind, id), {method: 'PUT', body, csrf, signal});
  return decodeAccess(await response.json(), access.kind, id);
}
