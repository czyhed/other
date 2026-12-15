# 01: 生产只读盘点与风险清单

Status: 待 AI 处理
Closed: 2026-12-15
Category: 缺陷

**What to build:** 交付一份能决定是否继续恢复 AI 调用记录的生产差异与风险清单，不改变生产状态。

**Seams:** 生产只读预检：实际部署入口、Redis 与 PostgreSQL 的只读元数据，以及已有调用日志查询与源码。

- [x] 记录时间、活动 Compose 和全量服务、API 镜像、投影进程状态、企业范围、数据库修订与 usage_calls 实际结构及行数；核对计价配置位置和 auth、skill、system 已有事件入口。
- [x] 核对 Redis 用量 Stream 键名、长度、最早事件时间、消费组及待确认数、AOF、淘汰与隔离策略；核对 Redis 与 PostgreSQL 一致恢复点和可恢复性。未知项不写成通过。
- [x] 列出事件标识、幂等与重领、死信、30 天过滤／清理、监控及恢复所需变更。Redis 不达标先上报；不做配置、迁移、服务启停、补写或模型请求；涉及真实生产钉钉／Magpie 凭据立即停步上报。

## Parent

[AJAZZ 生产调用日志恢复与平台审计](../spec.md)

## Comments

- 2026-12-15：2026-12-14 记录仍为历史基线。已核对生产发布与恢复手册，直连 SSH 到达认证阶段后被拒。OrcaTerm 已有会话从断开恢复为显示连接，窗口保留预期主机名，但只读主机识别命令未返回可核实结果。当前运行服务、Redis AOF／淘汰／积压及 PostgreSQL 一致恢复点仍待实测。本次未修改生产服务或数据。（本地集成基线 `b10e40cb42`。）
- 2026-12-15 前台 OrcaTerm 已取得生产主机和新时间回显。通过 API 容器既有 Redis 连接，只读核查当前企业的 `usage-reports:v1:{企业摘要}:events`。14:02:01（北京时间）实测 3,965 条，最早条目为 12-12 14:39:23，消费组 0、待确认 0。AOF 已开启（`appendonly yes`、`appendfsync everysec`、最近写入 `ok`），`maxmemory-policy noeviction`，`maxmemory 0`（未设 Redis 自身内存上限）。
- 活动 API 镜像前缀 `69dc57fb2620`。Docker 中含已停止容器在内的 `usage-projection` 实例为 0。PostgreSQL 只读事务两次核实 `usage_calls` 为 0 行，表有 18 列，数据库修订仍为 `0009_first_login_model_groups`，`usage_projection_receipts` 表不存在。直接启动旧 worker 无法提供本次要求的事务内回执。
- 已知 `/var/backups/ajazz-*` 目录下同时含 `postgres.dump` 和 `redis.rdb` 的最新一对文件为 12-14 12:16 左右，早于本次积压采样。文件时间不能证明跨库一致或隔离可恢复。当时尚缺当前恢复点及隔离恢复验证。
- 2026-12-15 完成生产盘点并关闭。活动 `ajazz-admin-managed` 为 API 和 Reader，`ajazz-shared-server` 为 PostgreSQL、Redis、Magpie，另有 `ajazz-ip-edge`。私网 `ajazz-shared-server_private` 已核实为内部网络。现网 `20261214-04` 有登录、登出、Skill 上传和下架路由，独立运维行为及统一审计仍需后续启用。当前企业的 `USAGE_PRICE_SCHEDULE` 为 0 项。旧队列需按 Stream ID 建事务回执、按企业和调用去重、重领未确认事件、隔离坏事件、停用 30 天清理并监测积压和心跳。AOF 每秒刷盘存在宕机时未刷盘的风险，`noeviction` 不能防止主机内存耗尽。
- 只读盘点后用户单独授权 03 执行生产修复。已核验用量范围内的新恢复点及隔离恢复结果，见 [12 月 15 日生产记录](../../../handoff/AJAZZ-生产管理后台发布与回滚.md#2026-12-15-用量入库恢复)。
