# 04 · 员工／部门用量和逐条日志 API

Status: 待评估
Category: 功能改进
Blocked by: 01

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**在 `backend/app/ajazz_admin/` 维护 `services/usage.py`、`api/routes/usage.py`、`contracts/usage.py`、`repositories/usage.py` 并在 `ajazz_workbench/main.py` 注册。新增 `backend/tests/test_admin_usage.py`。

**接口（拟新增）：**`GET /api/admin/usage?group_by=employee|department` 与 `GET /api/admin/calls`。消费 01 的投影；两者共用 `UsageFilter`（`from`、`to`、员工、部门、模型），明细另支持状态和 `call_id`。均分页；按开始时间和调用 ID 稳定排序明细。`UsageService.summary(enterprise, filters, group_by)`、`UsageService.calls(enterprise, filters)` 不接收 FastAPI Request。企业范围来自 `Admin`，不采信浏览器提供的租户标识。

- [x] 先写 `test_transfer_rollup_matches_drilldown`：员工甲两次调用分别在旧部门 800、新部门 200 Token；个人为 1,000，部门各自为 800 和 200；加一笔缺回执的已派发调用后 `confirmed_tokens == 1000`、`pending_usage_calls == 1`。用相同过滤条件从汇总查明细能核对每一笔。
- [x] 红：`python -m pytest -q tests/test_admin_usage.py`；再覆盖成功与异常计数、未派发拒绝、零调用员工、全量未知不冒充零、跨企业读、过期查询、分页同刻多条。
- [x] 公用同一 `[from,to)` UTC 窗口，缺省最近 30 天，超出可查时间返回校验错误。汇总按派发计次数，失败但有回执照计 Token；响应标明来源、覆盖起点及截至时间。启动未采满 30 天或投影缺口要显示覆盖不足。只开放元数据白名单，授权过滤在 SQL 分页和计数之前执行。
- [x] 绿：同一命令通过。用 01 夹具可独立验收查询，但必须等 03 的真实隔离调用与查询结果对上后，才宣称首批业务闭环完成。

- [x] 本地补验：投影积压量、最老积压时间与已知数据丢失分别返回；不可证不填零。冲突回执不计入已定价费用，原始费率和部门快照不改写。[隔离库合并后全量](/private/tmp/ajazz-local-accept.4cgWRdSy/capture/full-combined-c5feb3c5.log) 与 [发布候选后端门禁](/private/tmp/ajazz-local-accept.4cgWRdSy/release-b0c7a74f1f/logs/pytest.log) 通过。
- [x] `bfa26500` 本地补验：同条 PostgreSQL 查询读取列表与总数，投影并发测试通过；真实 HTTPS 越界空页保留总数，无匹配才为零。见[并发回归](/private/tmp/ajazz-local-accept.4cgWRdSy/projection/review246/combined/gate.log)和[真实浏览器复验](/private/tmp/ajazz-qa-filter.yVL6NR7O/live.log)。
- [ ] 用目标环境数据核对采集覆盖、部门归属和计价口径。

## Comments

- 2026-12-13 验收核对。原工单四项本地实现和验收完成。`04/red-transfer-assertion.log` 和 `qa/live-attempt5.log` 的 S06/S07 记录红灯、800/200 部门快照、1,000 已确认 Token，以及缺回执、超期拒绝和下钻。目标数据覆盖、部门归属及计价仍待核验。

- 2026-12-14 14:30–14:35（北京时间）生产 `20261214-04` 只读排查。数据库修订 `0009_first_login_model_groups`，`public.usage_calls` 已存在，表总数、近 30 天行数以及当前 API 使用实际企业范围调用 `UsageRepository.calls` 的总数均为 0。Redis 已发布和待消费均为 1,971 条事件，未见消费组、已移除计数或缺口标记。两次读取间积压未下降。主机未见 `ajazz_workbench.usage_projection` 进程，当前 `compose.adopt.yaml` 只有 API 与 Reader。事件与请求数不能等同。生产内部估价表为空，价格缺失不阻止日志入库。
- 后续生产变更需另行获准。在隔离环境演练同版单实例 `usage-projection`，核对企业范围、数据库、Redis 与恢复点，再单独接入现网。保留队列，禁止手工清空或重放模型请求。观察积压下降、无新增丢失告警、按调用 ID 去重入库、同窗日志与员工／部门汇总一致，另核实费率与无定价提示。队列上限为 10,000 条。此次只查状态，未启动服务或补数据。
