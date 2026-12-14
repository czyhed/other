# 10 · 可选等价重构：名册 API → Service → Repository → Model

Status: 待评估
Closed: 2026-12-13
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**触发：**优先整理已有代码可读性，或模型授权需要重复查询本企业目标员工和部门时再选。不要求在用量采集前完成。

**文件与接口：**在 `backend/app/ajazz_admin/` 由 `api/routes/roster.py` 调用 `services/roster.py` 和 `repositories/roster.py`；复用 `ajazz_workbench/models/roster.py` 与 `ajazz_workbench/repositories/roster.py::ensure_employee`。将 `list_employees(enterprise, page, page_size)`、`preregister(enterprise, data)`、`update_employee(enterprise, employee_id, changes)` 作为 Service 用例。API 保留 `Admin/Writer`、校验、HTTP 状态和审计对象；Service 统领事务，Repository 返回本企业范围内的行并保留锁语义。表结构与端点不变。

- [x] 先在隔离服务运行 `python -m pytest -q tests/test_admin.py tests/test_roster.py` 建基线，补 `test_roster_contract_before_after` 固定预登记首次 201、重复 200、部门／员工越界不可见、分页 total 及姓名相同不能合档。
- [x] 先抽列表与部门查询，再抽预登记、调部门和启停；每一步跑同一组测试。不要将 HTTPException 或 Request 下沉到仓储，也不将已共用的扫码 `ensure_employee` 重写一次。
- [x] 验收：原 URL、响应、CSRF、回滚与并发建档行为不变。`python -m pytest -q tests/test_admin.py tests/test_roster.py tests/test_workbench_auth.py` 通过；本卡不引入迁移或修改扫码路由。

## Comments

- 2026-12-13 验收核对。名册 API、业务逻辑与仓储已完成等价分层。`10/01-baseline.log`、`10/05-write-extraction.log` 和 `10/07-ticket-acceptance.log` 保留基线、逐步验证和 87 项通过的验收。
