# 02 · 查询投影、重放和 30 天清理

Status: 待评估
Closed: 2026-12-13
Category: 功能改进
Blocked by: 01

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**交付：**以 Redis Stream 传递最小调用元数据，独立消费者将其幂等写入 PostgreSQL。管理查询故障不应中断员工回复。

**文件：**新增 `backend/app/ajazz_workbench/services/usage_events.py`、`backend/app/ajazz_workbench/usage_projection.py`、`backend/tests/test_usage_projection.py`；接入 `ajazz/ajazz-ai-workbench/deploy/server/compose.yaml` 的独立 worker 入口及相邻 README。不开新外部端口。

**接口：**生产侧 `UsageRecorder.emit(event: UsageEvent) -> None`；消费侧 `project_batch(...) -> int` 返回已确认的消息数，使用 01 的 `UsageRepository.apply`。`expire_reports(before_utc) -> int` 只清理报表投影；不删额度、会话或原准入去重键。

- [x] 先写 `test_worker_reclaims_unacked_after_commit`：模拟写库提交后、消息确认前退出，重启后表中仍只有一条、待确认消息最终为零；再测消费者停机、畸形消息隔离及 30 天边界。
- [x] 红：`python -m pytest -q tests/test_usage_projection.py`，验证测试命中缺失行为。
- [x] 实现企业隔离的流、先提交后确认、重领未确认消息和定期到期清理。不要把未处理事件当已消费而静默截断。暴露投影截至时间、延迟与可核对的数据缺口；Redis 写入失败时记录不含负载的健康告警，不重发模型请求。查询投影延迟不等于零用量。
- [x] 绿：同一命令通过；隔离停启 worker 后验证追平，检查 Compose 只运行一个明确的消费入口，包含可靠重试与优雅退出。禁止以启动生产实例验收。

## Comments

- 2026-12-13 验收核对。本地投影、重放和清理验证通过。原始红绿记录在 `02/`，`projection-recovery.log` 验证停机期间调用成功、恢复后恰好投影一笔 200 Token。隔离 Compose 的消费入口、重试与优雅退出另补验。

- 2026-12-13 验收核对。仓库 Compose 的单个投影服务已在本机独立项目验证。镜像内投影代码与当前仓库一致，重复事件恢复为一条 200 Token 记录，Redis 停机触发重试，worker 正常退出并恢复。专项与名册回归合计 99 项通过。目标生产 Compose 接管由部署流程另行演练。
