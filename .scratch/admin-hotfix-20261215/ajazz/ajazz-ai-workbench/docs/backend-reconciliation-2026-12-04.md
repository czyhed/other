# 后端源码归并记录

2026-12-04 按用户要求，先完整比较线上运行版本，再统一到项目外层 `backend/`。本次没有重新部署生产、提交或推送，也没有读取生产私有配置、员工数据或真实聊天正文。

## 维护入口

后续后端开发、测试和镜像构建统一使用 `backend/`。`.scratch/v2-backend-release/compatibility-candidate/backend/` 保留为历史候选，不再作为维护入口；候选文件未改动。

## 比对依据与结果

来源是生产 API 容器 `ajazz-shared-server-api-1` 内 `/app` 的实际运行源码。捕获时间为 `2026-12-04T14:37:38.428906+00:00`，运行镜像为 `sha256:74f2798c530bd1ecb529751b4943d979c2f5900d6b2cb5082b84f7a1244b2692`。

范围覆盖全部 `app/`、`migrations/`、`requirements.txt` 和 `alembic.ini`，排除生成的 Python 缓存。容器 writable layer 未发现运行源码修改。每个文件下载后均校验字节数和 SHA-256。

| 对象 | 与线上相同 | 内容不同 | 缺失 |
| --- | ---: | ---: | ---: |
| 外层 backend（归并前） | 33 | 10 | 8 |
| 历史候选 backend | 50 | 0 | 1 个空 `.gitkeep` |
| 外层 backend（归并后） | 51 | 0 | 0 |

服务器宿主源码 `/opt/ajazz/ajazz-ai-workbench/backend/` 有 11 项缺失或内容不同，不能用它代替正在运行的容器源码。逐文件结果见 [JSON 清单](backend-reconciliation-2026-12-04.json)。这是有时间点的归并基线，不保证后续源码永远与生产一致。

## 实际归并

- 运行文件：替换 10 个、增加 8 个，最终 51 个文件全部与捕获版本逐字节一致。
- 测试：增加候选中的 7 个测试文件，更新 4 个共用测试/夹具；保留原有全部测试函数。对 usage 场景额外保留“字段缺失”“null”“有效用量”三类，避免增强对账断言时失去旧覆盖。
- 本地 Compose：仅补齐候选已有的四项 `ADMIN_*` 配置透传，原样交给 API，不传给 PostgreSQL/Redis。新增的配置测试在补齐前明确失败，补齐后通过。未修改或运行生产 Compose。
- 保留外层 `.env.example`、README 历史正文、空迁移占位、Dockerfile、开发依赖和其他测试。README 增加当前维护入口和历史说明的适用范围。
- 已带回的线上能力包括：默认已核验员工模型授权、配额保留、用量对账、工具续轮与流式结果、企业技能、员工公开网页工具接口及迁移合流。此处只描述服务端源码；客户端工具许可和实际供应商推理验收仍需分别判断。

## 验证

所有数据库测试使用本轮新建、动态端口且仅绑定 `127.0.0.1` 的 PostgreSQL 16 / Redis 7。测试身份、网关凭据和上游均为合成数据。设置了 `ROSTER_TEST_DATABASE_URL`、`AUTH_TEST_REDIS_URL`、`CAPS_TEST_DATABASE_URL`，最终没有因未配置服务而跳过测试。

| 检查 | 实测结果 |
| --- | --- |
| 归并前现有完整 pytest | 220 passed，1 个依赖弃用警告 |
| 归并前新增回归 | 2 项按预期失败：用量状态未对账、Compose 缺少管理员配置 |
| 归并后完整 pytest | 338 passed，无 skipped，1 个相同弃用警告 |
| Alembic heads | 唯一 head：`0005_merge_auth_and_skills` |
| 全新空库升级 | 成功到该 head，企业技能和员工撤权分支合流 |
| 原外层迁移历史升级 | 从 `0004_employee_auth_generation` 成功补齐技能分支并合流 |
| Python 编译检查 | `app/`、`migrations/`、`tests/` 通过 |
| 全量运行文件 SHA-256 | 51/51 一致，无额外本地运行源码 |
| Ruff 默认检查 | 2 项既有候选检查项，详见下段；未宣称全绿 |

Ruff 两项为 `app/ajazz_workbench/api/routes/workbench_auth.py:453` 的 B008（FastAPI `Depends` 用作默认参数）和 `tests/test_employee_web_route.py:2` 的 I001（导入顺序）。两者来自历史候选/生产版本，此次未为消除检查提示而改变已核验的源码。B008 涉及运行文件，修改会使归并结果偏离来源；I001 留待后续常规整理。没有关闭规则或在源码添加忽略。pytest 的警告为 Starlette 对使用 httpx TestClient 的弃用提示，基线中同样存在。

首次基线运行由本轮脚本设置了全局 `APP_ENV=test`，与默认 development 的现有断言冲突，得到 219 passed / 1 failed；查明后移除此全局覆盖，完整重跑得到 220 passed，没有修改产品或断言。

主测试解释器为 Python 3.13.18，生产为 Python 3.12。原开发虚拟环境缺少本次带回的 cryptography 依赖，因此最终使用新建隔离虚拟环境安装现有 requirements-dev；原环境依赖未改动。测试使用 pytest 8.4.2、FastAPI 0.165.1、cryptography 46.0.7、PyYAML 6.0.4、SQLAlchemy 2.1.9、Ruff 0.17.6。本次结果不能替代生产 Python 3.12 下的运行验收。

## 恢复与证据

归并前完整后端备份、Compose 原件、归并前摘要、线上源码摘要、差异表与本地测试日志保存在 [.scratch/backend-reconciliation-2026-12-04/](../.scratch/backend-reconciliation-2026-12-04/)。归档 SHA-256 见 JSON；归档中的原 69 个源码/文档文件逐项核验通过。

恢复时先在新的空目录解开 `pre-merge-backend.tar.gz`，按 `pre-merge-manifest.json` 校验，再与当前修改比较。不要直接解到维护入口覆盖后续工作。

临时执行脚本、原始捕获和新建虚拟环境位于 `/var/folders/kq/dz44fm994nz94zw2dfqnz_g00000gn/T/ajazz-backend-reconcile-1ry817ht/`。生产私有模型配置、密钥、会话或员工数据没有复制进源码或归档。只清理本轮创建的测试容器，既有容器和冻结发布目录保留。

## 执行选择与边界

仓库没有 HEAD，源码处于未跟踪状态；按用户指定目标原位归并，以完整备份、摘要冻结及覆盖前校验提供恢复与并发保护，没有初始化提交或使用依赖 commit 的 task/BASE 脚本。测试只生成了缓存，覆盖前检查确认既有源码未被并行修改。

源码归并保留线上行为，不重写这些已部署功能，也不借机修复生产逻辑。所有默认授权和配额语义通过回归验证；这不构成真实扫码或付费供应商推理验证。新供应商的服务器连通性问题不在本次任务范围。

本地新建隔离环境、保留恢复材料和补齐本地 Compose 是为使这次归并可验证、可恢复；代价分别为额外依赖安装/磁盘占用，以及以后使用本地模板时会实际传入操作者提供的管理员配置。生产配置与服务状态不因本次本地归并改变。

## 最终收尾

独立 Claude 复核核验了运行文件、恢复归档、冻结候选、既有测试保留、迁移日志和 Compose 差异，没有发现 Critical/Important 问题。审查时计划的检查框尚待收尾同步，已在完成收据齐备后更新。完整复核记录见恢复目录的 `final-review.md`。本次复核不构成全部既有运行逻辑的漏洞审计。

`2026-12-04T14:52:04Z` 最终只读检查确认生产 API、Magpie 的容器 ID、镜像、启动时间和健康状态与本地归并开始时相同，均为 healthy；API 仍于 `09:59:09Z` 启动，Magpie 仍于 `09:59:05Z` 启动。`14:53:08Z` 已删除本轮创建的两个独占测试容器及其测试卷，未处理其他容器。相应收据保存在恢复目录中。本次无提交、推送或生产部署。
