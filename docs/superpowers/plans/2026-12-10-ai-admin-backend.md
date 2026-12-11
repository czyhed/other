# AJAZZ 管理后台后端分层 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从员工用量和调用日志切入，把管理后台缺失的用例接入现有 FastAPI 后端，证明四层可以服务真实业务，而不是先搬完整个工程。

**Architecture:** 管理路由 → 业务 Service → 企业范围内的 Repository → ORM Model。监控由 Service 调用 Magpie 只读适配器，不造无用的 ORM；实时模型准入继续用 Redis 原子操作，不迁进查询数据库。报表采用现有 PostgreSQL 的独立元数据投影（账本的可查询副本），不建第二套授权或额度账本。

**Tech Stack:** Python 3.12+、FastAPI、Pydantic、异步 SQLAlchemy、Alembic、PostgreSQL、Redis；复用现有 httpx 与 pytest，不引入消息中间件或新服务框架。

**Spec:** [MVP 规格](../../../.scratch/ai-admin-mvp/spec.md) · [当前后端架构及分层建议](../../../ajazz/ajazz-ai-workbench/backend/ARCHITECTURE.md)

## Global Constraints

- 只拆后端；不改 React、员工客户端、生产配置或现有公开接口前缀，不为凑四层重写扫码、名册和 Skill。
- 员工与部门按调用时的可信名册身份归属；明细和汇总均限最近 30 天，只统计调用和 Token，缺回执不是零。不存正文、附件、工具参数、凭据或原始错误负载。
- 普通管理员和超级管理员可查本企业全部业务数据；系统设置仅超级管理员可用。保留同源 Cookie、写入 CSRF、会话撤销和登录限流。
- 个人显式授权（否则企业默认）∩ 部门上限 ∩ 可用目录。保留停用检查、脱敏、并发准入、额度和去重，不改固定渠道。
- 所有任务使用隔离测试库、Redis 和合成回执；测试跳过不是通过。未获授权不连生产、不发真实模型请求、不提交或推送 Git。

## Review Focus

| 失败场景 | 预期和负责工单 |
| --- | --- |
| 同一调用的事件重放、乱序，或写库成功但确认消息前进程退出 | 只计一次、最终状态不回退、可以恢复：[01](../../../.scratch/ai-admin-mvp/issues/01-usage-store.md)、[02](../../../.scratch/ai-admin-mvp/issues/02-usage-projection.md)。 |
| 原生 SSE 回复成功但不含 usage，或中途断流 | 回复与指标状态分别处理；不伪造 0，不写正文：[03](../../../.scratch/ai-admin-mvp/issues/03-usage-capture.md)。 |
| 员工跨部门调岗，查询窗口跨 30 天边界 | 按调用时部门对账，越界不泄露明细：[04](../../../.scratch/ai-admin-mvp/issues/04-usage-query.md)。 |
| 网页撤权与运维发布、旧票据调用相撞 | 下一次准入按生效修订复核，旧配置不恢复已撤销授权：[06](../../../.scratch/ai-admin-mvp/issues/06-policy-runtime.md)、[07](../../../.scratch/ai-admin-mvp/issues/07-policy-admin.md)。 |
| 管理员停用后旧 Cookie 仍在；监控源返回其他租户数据或敏感字段 | 旧会话拒绝；监控数据拒绝或白名单映射：[08](../../../.scratch/ai-admin-mvp/issues/08-admin-accounts.md)、[05](../../../.scratch/ai-admin-mvp/issues/05-magpie-read.md)。 |

---

## 任务分解与关键路径

工单路径按仓库约定归在 `.scratch/ai-admin-mvp/issues/`；每张卡含自己的文件、接口、红绿测试和交付条件。以下勾选项代表**待实施**，不是已经完成。

| 次序 | 任务（点击看实施步骤） | 前置 | 独立交付物 |
| --- | --- | --- | --- |
| 01 | [建立调用元数据 Model 和 Repository](../../../.scratch/ai-admin-mvp/issues/01-usage-store.md) | 无 | 可迁移、可幂等合并的 PostgreSQL 查询表。 |
| 02 | [建立报表事件投影与到期清理](../../../.scratch/ai-admin-mvp/issues/02-usage-projection.md) | 01 | 从 Redis 向查询表可靠投递；查询侧不扫描准入键。 |
| 03 | [接入原生推理和 gateway.v1 采集](../../../.scratch/ai-admin-mvp/issues/03-usage-capture.md) | 02 | 两条调用路径均能用同一 ID 关联员工、结果和实际用量。 |
| 04 | [交付用量 Service 与只读 API](../../../.scratch/ai-admin-mvp/issues/04-usage-query.md) | 01 | 有数据即可按员工、部门汇总并下钻；可先用仓储夹具测试。 |
| 05 | [适配 Magpie 概览与固定渠道查询](../../../.scratch/ai-admin-mvp/issues/05-magpie-read.md) | 部署版只读契约 | 两项只读管理端接口，不引入渠道编辑。 |
| 06 | [统一模型授权的读取和原子准入](../../../.scratch/ai-admin-mvp/issues/06-policy-runtime.md) | 无；先做新旧结果对照 | 管理预览、签票、实际调用使用同一授权规则。 |
| 07 | [交付部门与个人模型授权 API](../../../.scratch/ai-admin-mvp/issues/07-policy-admin.md) | 06 | 管理员可查看、修改和回读授权；并发更新有冲突反馈。 |
| 08 | [接入后台账号与角色生命周期](../../../.scratch/ai-admin-mvp/issues/08-admin-accounts.md) | 核对部署版账号来源 | 保留已有账号；新增或适配超级管理员的账号管理能力。 |
| 09 | [验证六菜单后端契约与旧链路](../../../.scratch/ai-admin-mvp/issues/09-backend-acceptance.md) | 03、04、05、07、08 | 六菜单接口回执，含原名册、Skill、登录和真实调用归集路径的隔离回归。 |

**建议交付节奏：**先做 `01 → 02 → 03`，`04` 在 `01` 后可同时开发；`03 + 04` 通过才算第一个四层业务闭环。`05` 和 `08` 的资料核对可提前；两者资料缺失不阻塞首批。`06 → 07` 单独评审，不和采集功能同批改变准入行为。`09` 集成已有和新增模块，不是向生产发布的指令。

## 存量代码：两张可独立选择的等价重构卡

以下只整理结构，不增加产品能力；不阻塞 01—09，也不随 MVP 自动启动。若当期目标只是提高已有代码的可读性，先选 **10**，用现有端点对照改前改后结果，再决定是否值得做 **11**。

- [10 · 员工名册：分离 HTTP、业务事务和 ORM 查询](../../../.scratch/ai-admin-mvp/issues/10-roster-layering.md)。不动扫码身份核验、Redis 票据或表结构。
- [11 · 企业 Skill：分离发布用例和记录仓储](../../../.scratch/ai-admin-mvp/issues/11-skill-layering.md)。不改签名、下载协议或历史版本。

## 文件与分层约定

以下均相对 `ajazz/ajazz-ai-workbench/backend/`。新 Python 包随第一个实际模块添加 `__init__.py`，不单开搭脚手架工单。

| 放在哪里 | 谁负责什么 |
| --- | --- |
| `app/ajazz_admin/api/routes/`、`app/ajazz_admin/api/dependencies.py`、`app/ajazz_admin/contracts/` | 管理身份与 CSRF 依赖、HTTP 入参和错误映射。新增端点在 `main.py` 注册，不能让员工 Bearer 获得管理权限。 |
| `app/ajazz_admin/services/` | 统一 30 天窗口、归属、授权、账号撤销等业务规则，不依赖 FastAPI 请求对象。 |
| `app/ajazz_admin/repositories/`、`app/ajazz_workbench/models/`、`migrations/versions/` | 可查询数据与版本控制。仓储必须接收受信任的企业范围。只在确有持久化需求时增加表。 |
| 现有 `gateway_calls.py`、`hermes_chat.py`、`model_policy.py`、`gateway_deployment.py` | 仅在真实调用边界增加窄接口。不迁移调用正文，不把业务事务拆成可被并发穿过的多步检查。 |

**所有工单的执行门槛：**从 `backend/` 用匹配依赖的 Python 运行卡中 pytest 命令；需要活依赖的测试使用独占回环服务。每卡先跑指定测试确认有意义的失败，再实现、跑到通过并保留失败输出。已有行为已受测时保留绿色基线，不人为破坏代码制造红灯。若发现目标迁移号或 API 已被其他工作占用，先核对再调整；不覆盖已有工作。每项通过后独立交付审查，不自动提交。
