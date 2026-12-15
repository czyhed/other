# 调用记录与平台审计月度归档

`python -I -m ajazz_workbench.monthly_archive run` 检查在线 `usage_calls.started_at` 和 `audit_log.created_at`。按源 PostgreSQL 的 UTC 时钟取本月第一天，再减 12 个日历月，只处理严格早于这个界线的整月。例如 2026-12-15 运行时，2025-12-01 00:00 UTC 起的记录继续在线，2025-11 是最近可归档月份。每日重扫两表，所以迟到的数据仍可进入原月份。已归档数据、Stream、投影回执和既有查询窗口由各自模块管理。

## 开通前与目标验收

1. 在获准的私网主机上用专用身份挂载 NAS。用 `findmnt -T "$ARCHIVE_MOUNT"` 核实挂载来源与文件系统，用 `df -h "$ARCHIVE_MOUNT"` 核对可用量和服务账号配额。预留源库事务/WAL、一个月的本机临时导出、恢复库暂存及索引空间。NAS 要容纳旧版本与新批次，容量测算须包括迟到写入。验证文件及目录 fsync、同目录原子 rename 和断开重连后的持久读回。记录管理员、时间、容量与权限结果。只给作业一个已存在的专用目录，限制其他写入者，关闭目标目录 TTL 和底层自动删除。
2. 给这份数据集选一个 UUID 作为 `ARCHIVE_ID`。在实际挂载根下创建仅作业账号可用的 `$ARCHIVE_MOUNT/$ARCHIVE_ID/`，用文件 `source` 固定允许的源库身份。文件仅一行，取自源库的下列查询。数据库恢复、更换集群或目录迁移后需人工重新核对身份和归档链。归档命令不会初始化目录。

   ```sql
   SELECT system_identifier::text || '/' || oid::text
   FROM pg_control_system(), pg_database WHERE datname = current_database();
   ```

3. 准备一座独立的空恢复库，按归档对应的应用版本执行 `alembic upgrade head`，将该库的数据库注释设置为 `ajazz-archive-restore:<ARCHIVE_ID>`。源库和恢复库都需能查询上述身份。归档角色需读两表及必要系统目录，恢复端需要 TEMP；在线清理另需源库 TEMP 和受控的两表 DELETE 权限。永久恢复需要在隔离库的两表上锁和写入。仅使用受控管理连接，不给应用请求角色清理权限。
4. 在服务的私有 `/etc/ajazz/monthly-archive.env` 中提供 `ARCHIVE_MOUNT`（绝对挂载根）、`ARCHIVE_ID`、`ARCHIVE_SOURCE_DSN` 与 `ARCHIVE_RESTORE_DSN`（asyncpg 原生 PostgreSQL URI）。在受限环境中注入连接值，避免出现在命令行、日志、示例和工单里。恢复命令只连接恢复库。配置指向专用空库，防止把读回作业接到业务库。

暂停归档 timer 和清理，停止旧用量投影程序，等待在途事务结束。备份源库，在源库和隔离恢复库运行 `alembic upgrade head`，再用 `alembic current --check-heads` 核对本版 `0015_usage_denial_aliases`。迁移按企业、调用键及原记录指纹核验现存投影回执，只回填确实观测到的其他请求号。先升级归档程序、API 和用量投影程序，再启用生产者并恢复归档。源库归档角色还需读取 `usage_projection_receipts` 的 `enterprise_id`、`call_id`、`denial_request_id`、`denial_witness` 并执行 `public.usage_denial_witness(public.usage_calls)`。隔离恢复只需两表数据。归档账号还需对 `public.archive_publications` 有 SELECT、INSERT 权限，对 `public.archive_checkpoints` 有 SELECT、INSERT、UPDATE 权限。源库备份须包含这两张表。归档作业同时使用两个源库连接，恢复命令仍只连接隔离库。

格式 2 将实际观测的其他拒绝请求 UUID 按序保存在调用行，校验可唯一对应的审计行 ID、企业、请求 UUID 和调用 ID 的 SHA-256。公开列表保留首次请求号（可为空），单条关联返回本次审计的精确 UUID。格式 1 使用历史列清单和原关联算法验证，保留原文件、校验值和检查点，支持新旧混合批次。仅凭旧两表无法补出已丢失回执中的其他请求号。`missing_denial_link` 表示有效回执中的请求号缺失。`unverified_denial_link` 表示已保存的别名缺少同企业、同调用、同 UUID 的回执，或其中至少一个指纹与当前拒绝行不符。两种情况均保留在线行，检查投影版本、原调用与回执后重试。恢复库从独立保存的 `--expect-batch` 核验历史归档，恢复和审阅无需投影回执。已写格式 2 的归档须保留兼容读者及迁移后数据库。

**首次引入检查点时的已有归档。** 暂停 timer 和清理，按独立保存的回执清点所有已归档月份，包括在线已清空的月份。对每个月用空隔离库执行下方带 `--expect-batch` 的恢复，核对企业、行数与链接。由管理员将核准的月份首日、数据集 UUID 和回执末批写入源库 `public.archive_checkpoints(month, dataset_id, batch)`，再恢复调度。升级脚本创建空表，无法从源库在线行推知历史月份。回执缺失、月份目录缺失或恢复不符时保留在线行，先从独立备份核对。源库和 NAS 同时回退时也要重新核对外部保存的回执。

## 运行、验证与清理

将当前 backend wheel 及依赖装入服务使用的 `/opt/ajazz/venv`。先以 `ajazz-archive` 身份运行一次 `run`。每个到期月得到一个 JSON 回执，包含批次编号和清单 SHA-256、两表行数、按企业精确匹配的模型请求数、历史空请求数、实际移除数。将成功回执另存为恢复时的预期批次凭证。无到期记录时退出码为 0，输出为空。

归档目录为 `<UUID>/YYYY-MM/<序号>-<清单SHA256>/`。每批含两份按主键排序的 PostgreSQL COPY 文本和 `manifest.json`，记录列名与类型、行数、SHA-256、源库身份、前序批次和关联核对值。两个表来自同一可重复读事务。发布后将目标文件导入隔离库的类型化临时表，重新导出并对比完整行、日期、企业及请求关联。模型行的详情请求号必须与列相同，同企业该请求必须有唯一一笔调用。历史空值原样恢复。归档开始时，在同一事务快照内按企业、精确请求 UUID 查找有效模型审计对应的所有在线调用。若涉及到期行，候选调用分散在多个 UTC 月，或唯一调用与审计不在同月，作业返回 `cross_month_link`，保留在线行供核对。该检查先于所有月份的发布和清理。结论仅覆盖当时可见的在线行；历史回执仍证明其原快照，之后的新写入或先前已清理的月份须结合对应批次独立复核。

将随附的 `.service` 与 `.timer` 部署到 systemd 系统单元目录后，可启用 `ajazz-monthly-archive.timer`。任务每天 03:15 UTC 执行，重启后补跑错过的检查。`systemctl list-timers ajazz-monthly-archive.timer` 查看下次运行时间，`journalctl -u ajazz-monthly-archive.service` 查看回执及本地 `archive_failed` 告警。失败返回非零；服务进程崩溃也应检查单元失败状态。监控对接可消费退出状态和白名单错误码。本地 journald 接收不能代替腾讯云送达回执。

**在线清理必须显式执行 `run --cleanup`。** 先核对备份、样本恢复回执并获授权。例行 timer 默认仅归档。需要经系统操作审计执行清理时，将该命令配置为获准的 `cleanup-postgres` 一次性作业，再通过 `python3 deploy/server/operation_job.py --run cleanup-postgres` 执行并暂存实际退出状态。企业标签须来自部署配置并符合此次数据范围。若审计投递失败，用 `--replay <原容器ID>` 重投原结果。#05 本地 overlay 中同名作业清理的是其演练文件，须由部署方显式配置本归档命令后才可用于在线清理。

同一源库同一时间只允许一个归档任务。相同快照复用原批次，变化的快照追加新批次。清理事务用已读回的归档再次恢复到源连接的临时表，逐行同时比较主键和完整行值；新增记录留给下次运行。快照里的记录被并发更新会中止，重试时归档更新后的内容。任一月份出错，整次在线删除回滚，已发布文件保留。发现非预期触发器、外键依赖、规则或分区会停止清理。大量到期月份会延长事务并占用 WAL，先在隔离环境按实际体量验证运行窗口。

发布前，作业先把待发布的清单摘要作为意向写入源库 `archive_publications`，再原子重命名文件。重试只接受已核准末批之后能逐一匹配发布意向的批次，并重新读回。已核验末批写入 `archive_checkpoints`；启用清理时，该写入与整次在线删除在同一事务提交。无在线到期行的月份仍核对检查点和清单链，并逐批读取两份数据文件、比对 SHA-256；仅校验字节，不重写文件或把历史行重新导入数据库。安排例行检查窗口时须计入读取全部历史归档的耗时。若出现 `file_checksum`、`checkpoint_history`、`checkpoint_dataset` 或 `unregistered_history`，保留两端证据，按独立回执核对并恢复正确的目录后重试。

## 样本恢复与故障处置

在新的、已迁移并带恢复标记的库中执行 `python -I -m ajazz_workbench.monthly_archive restore YYYY-MM --expect-batch <回执中的批次号>`。这会自动核对目录中最后一批与独立保存的回执；缺批次或末批缺失须先排查。恢复逐批校验前序关系、文件摘要、行数及类型化读回，按主键将最新版本落入两张空表。整次恢复在一个事务内完成。多次审阅使用新的空恢复库。隔离库供只读核查，审计自增序列不作为业务续写入口。

```sql
SELECT enterprise_id, count(*), count(*) FILTER (WHERE request_id IS NULL) AS legacy_null
FROM usage_calls GROUP BY enterprise_id;
SELECT detail_json->>'enterprise_id' AS enterprise, count(*),
       count(*) FILTER (WHERE request_id IS NULL) AS legacy_null
FROM audit_log GROUP BY 1;
WITH ids AS (
  SELECT enterprise_id, call_id, request_id FROM usage_calls WHERE request_id IS NOT NULL
  UNION SELECT enterprise_id, call_id, unnest(denial_request_ids) FROM usage_calls
), calls AS (
  SELECT enterprise_id, request_id FROM ids GROUP BY enterprise_id, request_id HAVING count(*) = 1
)
SELECT c.enterprise_id, count(*) AS linked FROM calls c JOIN audit_log a
  ON c.enterprise_id = a.detail_json->>'enterprise_id' AND c.request_id::text = a.request_id
WHERE a.category = 'model' AND a.detail_json->>'request_id' = a.request_id GROUP BY 1;
```

挂载、空间、权限、校验、schema 或恢复失败时先暂停清理，保留在线月份、失败批次与 `.pending-*` 目录。恢复连接后重新运行归档；重试会校验该月历史批次。遇到已发布批次损坏，用可信快照与外部保存的回执核对并由管理员修复，作业不会覆盖或删除 NAS 归档。数据库提交时断连属于结果未知，先核对源库和批次回执，再按同一命令重试。停用 timer 并等待正在运行的任务完成即可暂停调度。

真实 NAS 私网连接、权限、容量、掉线恢复、样本月与外部告警送达均需现场授权后的独立回执。本地替身验证仅覆盖归档程序和 PostgreSQL 恢复路径。

## 本地发布门禁（#11）

只用本次新建的私有 Docker 网络、独立 PostgreSQL 和唯一可丢弃卷；为资源分配 `ajazz-audit10-<随机值>` 前缀。隔离测试进程需在 `127.0.0.1:5432` 连接本次 PostgreSQL，可与数据库容器共享网络命名空间。将新卷挂为独立挂载点，例如 `/nas`。数据库只在隔离网络内接受本地演练身份 `postgres`。用同一 backend wheel 建立仅供克隆的 `template_archive` 数据库并运行 `alembic upgrade head`。从当前 backend 目录执行：

```sh
ARCHIVE_TEST_VOLUME=/nas ARCHIVE_TEST_PREFIX="$isolated_prefix" \
  python -m pytest --capture=sys -q -s tests/test_monthly_archive.py
```

这项门禁每例从迁移模板创建独立源库和恢复库，合成历史时间戳并调用正式归档 CLI。`-k sample_month` 可单跑两表恢复与同企业关联，`-k concurrent_writer` 覆盖跨导出窗口的更新与插入。已安装 wheel 还会通过定时服务的 `ExecStart` 参数执行两次。保存运行日志、源库保留数量、恢复库 SQL 查询和样本批次清单。替身的容量与权限结果只用于本地验收。

## 将来的按月分区

本期沿用普通表。若 `usage_calls` 扫描和清理成本达到运行上限，先对真实月份规模测量执行计划、写负载和 WAL。候选设计按 `started_at` 做 UTC 月范围分区。现有 `(enterprise_id, call_id)` 全局去重键不含时间列，应先设计跨分区唯一性与迟到更新路由（例如独立身份表），并验证 `(enterprise_id, request_id)` 精确查询。在隔离副本回放、按月回填、对账并演练切换和回滚。经评审后再迁移和调整本任务的普通表保护；移除历史分区仍须独立证明每行已有可恢复归档。
