# 04 · 员工／部门用量和逐条日志 API

Status: 待评估
Category: 功能改进
Blocked by: 01

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**在 `backend/app/ajazz_admin/` 维护 `services/usage.py`、`api/routes/usage.py`、`contracts/usage.py`、`repositories/usage.py` 并在 `ajazz_workbench/main.py` 注册。新增 `backend/tests/test_admin_usage.py`。

**接口（拟新增）：**`GET /api/admin/usage?group_by=employee|department` 与 `GET /api/admin/calls`。消费 01 的投影；两者共用 `UsageFilter`（`from`、`to`、员工、部门、模型），明细另支持状态和 `call_id`。均分页；按开始时间和调用 ID 稳定排序明细。`UsageService.summary(enterprise, filters, group_by)`、`UsageService.calls(enterprise, filters)` 不接收 FastAPI Request。企业范围来自 `Admin`，不采信浏览器提供的租户标识。

- [ ] 先写 `test_transfer_rollup_matches_drilldown`：员工甲两次调用分别在旧部门 800、新部门 200 Token；个人为 1,000，部门各自为 800 和 200；加一笔缺回执的已派发调用后 `confirmed_tokens == 1000`、`pending_usage_calls == 1`。用相同过滤条件从汇总查明细能核对每一笔。
- [ ] 红：`python -m pytest -q tests/test_admin_usage.py`；再覆盖成功与异常计数、未派发拒绝、零调用员工、全量未知不冒充零、跨企业读、过期查询、分页同刻多条。
- [ ] 公用同一 `[from,to)` UTC 窗口，缺省最近 30 天，超出可查时间返回校验错误。汇总按派发计次数，失败但有回执照计 Token；响应标明来源、覆盖起点及截至时间。启动未采满 30 天或投影缺口要显示覆盖不足。只开放元数据白名单，授权过滤在 SQL 分页和计数之前执行。
- [ ] 绿：同一命令通过。用 01 夹具可独立验收查询，但必须等 03 的真实隔离调用与查询结果对上后，才宣称首批业务闭环完成。
