# 07 · 部门和个人模型授权管理接口

Status: 待评估
Closed: 2026-12-13
Category: 功能改进
Blocked by: 06

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**在 `backend/app/ajazz_admin/` 维护 `api/routes/models.py`、`services/model_access.py`、`contracts/model_access.py` 和按企业查目标的仓储方法；复用 06 的共享快照，在 `ajazz_workbench/main.py` 注册。新增 `backend/tests/test_admin_models.py`。

**接口（拟新增）：**`GET /api/admin/models`；`GET/PUT /api/admin/departments/{id}/model-access`；`GET/PUT /api/admin/employees/{id}/model-access`。员工 PUT 的 `mode=default|custom` 明确区分恢复默认和自定义空名单；写入带 `expected_revision`。员工读回含 `mode`、已配置名单、实际生效名单、未生效原因及修订；不输出私密上游配置。

- [x] 先写 `test_model_access_roundtrip_and_conflicting_revision`：同一修订发起两个不同写入仅一个成功，另一个 409；员工读回与 06 的实际生效集合相同。覆盖 CSRF、其他企业 ID、越部门授予、未批准模型、空名单、恢复默认。
- [x] 红：`python -m pytest -q tests/test_admin_models.py`。
- [x] 在 API 复用 `Admin`/`Writer`；Service 根据受信企业解析目标与最新部门，交给 06 的 CAS 同步执行业务检查和变更审计。拒绝过期的上下文，不写无效修订。普通与超级管理员均可用；不给他们写渠道或运维默认策略的接口。
- [x] 绿：同一命令通过；用原生模型会话测试新增授权在重新取票后可用，撤权后旧票下一次调用被拒；审计只保留操作元数据。

## Comments

- 2026-12-13 验收核对。原范围的授权写入、冲突、错误回显、版本审计及员工调用均通过隔离验收。见 `07/red-roundtrip.log`、`preview/acceptance-baseline.log` 和 `qa/live-attempt5.log` 的 S03/S04。生产手动赋组闭环由 19 跟踪。
