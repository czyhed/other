# 06 · 模型授权规则与实际准入共用一个版本

Status: 待 AI 处理
Closed: 2026-12-13
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**交付：**先使授权可被安全读取、修改并在准入处执行，本卡不开放网页写接口。现有运维默认名单、企业目录、脱敏和额度保持权威。

**文件：**在 `backend/app/ajazz_workbench/` 新增 `services/model_access.py`、`repositories/model_access.py`、`contracts/model_access.py`；修改 `model_policy.py`、`gateway_calls.py::_RESERVE`、`gateway_deployment.py`；新增 `backend/tests/test_model_access_runtime.py`。存储选用与现有准入同一 Redis 的独立、持久化管理修订，不要求 PostgreSQL/Redis 跨库提交。

**接口：**`resolve_access(personal, enterprise_default, department, catalog) -> frozenset[str]`；`personal=None` 代表继承默认，空集合表示明确无权。`ModelAccessRepository` 提供 `read_snapshot(enterprise, employee, department)` 与按期望修订的 `compare_and_set(enterprise, target, expected_revision, change, actor)`；写后返回新修订，冲突不改变状态。明确管理修订与部署策略版本不同，不能因为一个人调整就使全企业员工会话失效。

- [x] 先写 `test_explicit_empty_is_not_inherited`、`test_revoke_between_preview_and_reserve_denies_dispatch`：部门 A/B、默认 A、个人 B 只得到 B；部门撤 B 后，即使旧票含 B，下一次预留仍不得派发；重新允许 B 时已有个人配置恢复。
- [x] 红：`python -m pytest -q tests/test_model_access_runtime.py`；增加调岗、无有效部门、目录缩小、并发部署、重复发布不重置额度和未编辑员工结果不变的对照。
- [x] 以旧发布策略为未覆盖目标的基线；管理修订覆盖对应目标的模型名单，不覆盖目录、脱敏或额度。目录可见性和 `_RESERVE` 原子检查共同读取同一修订；同步调整旧的员工/部门名单检查，避免它在别处按旧文件再次否决或放行。部署与管理写入在 Redis 内校验版本并原子提交；拒绝过期写入，部署重发不删除管理覆盖。
- [x] 绿：`python -m pytest -q tests/test_model_access_runtime.py tests/test_default_employee_policy.py tests/test_gateway_calls.py tests/test_gateway_deployment.py tests/test_employee_inference.py`。切换前按合成旧策略做一致性检查，不一致则停；旧发布器和旧 API 退出后才允许 07 开写。回退须冻结写入并保留修订，不能简单回旧代码重开推理而使撤权失效。

## Comments

- 2026-12-13 关闭。提交 `4722d053` 已实现版本化授权和逐次调用准入。原始红灯 `06/red-reservation.log` 捕获旧票未及时撤权；本轮隔离回归通过旧票撤权、显式空名单、调岗、策略并发及重发保留授权和额度等测试，与 01 合计 95 项通过。发布切换和回退仍按本卡约定执行。
