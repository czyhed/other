# 09 · 隔离环境六菜单后端联调与分层收口

Status: 待评估
Category: 功能改进
Blocked by: 03, 04, 05, 07, 08

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**新增 `backend/tests/test_admin_mvp_integration.py`；引用而不复制 `tests/test_admin.py`、`tests/test_workbench_auth.py`、`tests/test_company_skill_routes.py`、`tests/test_gateway_calls.py`；更新 `backend/ARCHITECTURE.md` 使其准确区分已实施与仍待实施的模块。交付脱敏契约回执到本功能目录 `acceptance.md`。

**接口：**本卡没有新路由。组合前序卡的真实 FastAPI 接口、同一测试企业的名册、隔离 PostgreSQL/Redis、合成 Magpie 响应。验证六菜单的管理 API 与员工调用链，不将此卡表述为 React 页面或生产扫码已验收。

- [x] 先列“菜单 → API → 正向结果 → 拒绝/不可用结果 → 证据”，补最小跨模块测试 `test_admin_to_employee_call_to_usage`：在部门上限内给员工授权 → 刷新员工模型会话 → 一次合成推理 → 等待投影 → 管理汇总下钻到同一条日志。
- [x] 基线：`python -m pytest -q tests/test_admin_mvp_integration.py`。缺失的接口、集成错误或无可用服务分别记为失败/阻塞，不把测试未收集或跳过当通过。
- [x] 隔离联调完成名册预登记、调部门、停用／恢复及旧凭据拒绝；Skill 按部门签名发布且撤回后旧下载入口拒绝；普通管理员可查本企业用量，不能管理后台账号。
- [ ] 用获准部署版数据核对平台概览和网关映射只返回真实可证字段，并补齐 05、08 尚缺的目标环境证据。
- [x] 验证：`python -m pytest -q tests/test_admin_mvp_integration.py tests/test_admin.py tests/test_workbench_auth.py tests/test_company_skill_routes.py tests/test_employee_inference.py`，并附各工单专项回执。对照接口和采集事件字段白名单验证没有正文、凭据、附件、原始错误体。保留完整失败输出，仅在合成隔离数据上执行。
- [x] 更新架构导览及交付回执。名册或 Skill 只有发现行为缺口，或明确的重复业务规则时，才安排候选工单 10 或 11；不以“所有 routes 都改成四层”作为验收条件。生产切换与回滚演练须另获授权。

## Comments

- 2026-12-13 验收核对。本地综合回归、跨模块合成调用用量下钻、名册、Skill 和普通角色均有验收。见 [API 验收记录](../acceptance.md) 及 `accounts/final-integrated-gate.log`。目标概览和渠道、账号来源及扫码证据仍待补齐，维持部分验收。

- 2026-12-13：22／23 本地联合回归通过。以合成身份走员工核验、部门补齐、默认组取票、人工调岗、旧票拒绝及新部门调用；历史调用部门和价格不变。候选 `e7602a66` 完整后端 586 项通过，不替代目标环境验收。

- 2026-12-13 两条员工推理路径的治理修订、限流、连接重试与记账联合验收新增 [25](25-gateway-governance.md)。

- 2026-12-14 生产只读概览和渠道核对已通过，05 已关。04 仍缺入库与对账，08 仍缺普通管理员启用及恢复验证。综合验收保持开放。
