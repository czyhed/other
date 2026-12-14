# 01 · 调用元数据模型与幂等仓储

Status: 待 AI 处理
Closed: 2026-12-13
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**交付：**新的 PostgreSQL 报表表，仅记录允许公开的调用元数据。Redis 仍是准入、去重和额度的权威来源。

**文件**（相对 `backend/`）：新增 `app/ajazz_workbench/contracts/usage.py`、`models/usage_call.py`、`repositories/usage.py`（后两项也在 `app/ajazz_workbench/` 下）、`migrations/versions/0006_usage_calls.py`、`tests/test_usage_repository.py`；接入现有 `models/__init__.py` 的元数据注册。迁移父版本应为实施时的唯一 head，当前是 `0005_merge_auth_and_skills`。

**接口：**`UsageEvent` 是不含原始负载的事件快照；`UsageRepository.apply(session, event: UsageEvent) -> None` 在调用者的事务内合并。键 `(enterprise_id, call_id)`；字段含不可改写的员工、当时部门、开始时间 UTC、模型 ID，以及 `dispatched`、调用状态、耗时、允许的错误分类、可空的输入/输出/总 Token 和用量确认状态。索引覆盖企业+时间+调用 ID、企业+员工/部门+时间。

- [x] 先写 `test_replay_does_not_double_count`：同一调用先记录派发、再记录可信 `5+3=8`、重放两次后，断言 `rows == 1`、`total_tokens == 8`。另测迟到的开始事件不覆盖结束态、不同企业隔离、冲突归属不可改写、真实零值与未知 `NULL` 不混淆。
- [x] 红：`python -m pytest -q tests/test_usage_repository.py`，确认失败来自缺少仓储或行为。
- [x] 实现模型、索引和幂等合并；可信回执可将未知推进到已确认，矛盾回执留待核对，不累加；数据契约拒绝正文、token 字符串等非白名单字段。先登记业务模型，不为每张表创建通用 CRUD 基类。
- [x] 绿：同一命令通过；在临时 PostgreSQL 从当前 head 升级、验证初始化及回退后再升级。不对业务库运行。此卡不接推理路由。

## Comments

- 2026-12-13 关闭。提交 `738111cf` 已实现调用元数据表、迁移和幂等仓储。原始红灯 `01/02-red-replay.log` 验证重放缺少目标记录，隔离库 `migration-roundtrip.log` 记录升级、降级和再升级通过；本轮隔离 PostgreSQL/Redis 回归含 `test_usage_repository.py`，与 06 合计 95 项通过。
