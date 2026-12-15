# Backend Reconciliation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将外层 `backend/` 统一到当前线上运行版本，并保留本地测试、开发配置和可追溯证据。

**Architecture:** 以生产 API 容器 `/app` 内的实际文件为运行源码依据。候选快照只作为经 SHA-256 验证后的辅助来源；服务器宿主磁盘源码不是运行版本的替代依据。仅本地归并，不修改或部署生产服务。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、PostgreSQL、Redis、pytest、Ruff。

**Spec:** 用户本轮指令：“先和线上完整比对，再统一到外层backend”。

## Global Constraints

- 生产只读；不读取私有配置、员工数据或凭据内容，不调用真实模型。
- 不修改 `.scratch` 冻结候选，不删除旧目录，不提交或推送，不重置已有工作。
- 所有覆盖先备份并冻结摘要；执行时遇到并发改动停止覆盖该项。
- 运行文件逐项核对全部 `app/`、`migrations/`、`requirements.txt`、`alembic.ini`；Dockerfile、测试、开发依赖和 README 不在生产运行文件集合中，另行核对。
- 测试使用本地新建、仅绑定回环地址的独占 PostgreSQL/Redis，不使用生产数据库，也不修改已有开发环境依赖。

## Review Focus

- 服务器宿主源码落后于镜像：保存两者摘要，采用运行容器文件。
- 本地独有文件被覆盖：保留 `.env.example`、README 和空迁移占位，并保存完整归并前副本。
- 迁移分支缺失：合并企业技能与员工撤权迁移，验证单一 head 和空库升级。
- 默认员工授权及配额行为遗漏：纳入 `test_default_employee_policy.py` 和策略回归。
- 测试夹具不完整或使用错误服务：核对候选与外层测试差异，设置独占回环服务 URL 并报告跳过项。

---

### Task 1: 全量取证与差异表

**Files:** 创建本轮临时工作目录的 `live-manifest.json`、`live/backend/`、两份 comparison JSON 和 diff；最终保存摘要到 `docs/backend-reconciliation-2026-12-04.json`。

**Interfaces:** 输入只读 SSH 连接和正在运行的 API 容器；输出每个路径的字节数和 SHA-256，以及外层/候选/宿主源码差异。

- [x] 冻结线上镜像 ID，读取全部运行源码及迁移，下载到独立临时目录并逐文件验证。
- [x] 检查容器 writable layer：无运行源码改动。
- [x] 完整比较外层、候选和宿主源码；已发现 51 个运行文件，候选匹配 50 个、仅缺空 `.gitkeep`；外层匹配 33 个、不同 10 个、缺失 8 个；宿主源码不同或缺失 11 个。
- [x] 记录本地所有后端文件的归并前摘要，建立可恢复副本。

### Task 2: 归并运行代码及测试

**Files:** `backend/app/`、`backend/migrations/`、`backend/requirements.txt`；候选新增的 7 个测试文件及变更的 4 个夹具/测试文件。

**Interfaces:** 运行文件最终字节必须等于 Task 1 的 live manifest；测试源采用已匹配运行源码的候选，保留其他本地测试。

- [x] 在独立本地 PostgreSQL/Redis 上运行归并前的现有测试，保存基线。
- [x] 对 `app/`、迁移、依赖逐文件归并生产版本；不删除本地独有文件。
- [x] 根据独立读取结果归并候选新增测试和更新的共享夹具，确保没有丢失既有测试覆盖。
- [x] 核对全部 51 个运行文件一致，列出每个新增、变更和保留文件；保存动作 manifest。

### Task 3: 验证并固定维护入口

**Files:** 更新 `backend/README.md`，增加 `.scratch/v2-backend-release/README.md`，创建本轮归并记录和摘要清单。

**Interfaces:** 外层 `backend/` 是唯一日常维护入口；`.scratch` 明确为历史发布证据，清单绑定来源镜像和检查时间。

- [x] 用独占测试库执行 `alembic heads` 和 `alembic upgrade head`，检查迁移合流。
- [x] 从外层 `backend/` 运行完整 pytest；失败先定位，区分原有问题和此次归并问题。
- [x] 运行 Ruff 和 Python 导入/语法检查；Python 3.13.18 编译通过，Ruff 有 2 项既有候选检查项，按记录保留。原环境缺少 cryptography，最终使用同解释器新建隔离虚拟环境，不修改原环境依赖。
- [x] 独立复核本地 hash 与完整运行文件 manifest，确认本地独有材料和归并前备份存在。
- [x] 写明验证范围、失败或跳过项；停止并清理仅本次创建的临时测试容器。
- [x] 最后只读检查生产容器镜像/启动时间，确认未发生部署；向用户报告入口、归并数量和验证结果。

不创建 git commit；用户没有要求提交。用户已明确要求执行以上归并，本计划作为实施记录，不再等待重复授权。

## 完成回执

- 归并前 pytest：220 passed；归并后：338 passed，无跳过，1 个相同依赖弃用警告。
- 51 个运行文件与线上捕获的 SHA-256 全部一致；候选的 81 个文件保持冻结。
- 唯一迁移 head 为 `0005_merge_auth_and_skills`；空库与原 `0004` 历史均升级通过。
- 独立 Claude 复核未发现 Critical/Important 问题；审查时尚待同步的计划检查框已在收尾时依据收据更新。
- 本轮测试容器已清理；生产 API/Magpie 的容器 ID、镜像、启动时间和健康状态在前后检查中一致。
- 完整结果和限制见 [归并记录](../../backend-reconciliation-2026-12-04.md)，恢复归档位于 `.scratch/backend-reconciliation-2026-12-04/`。
