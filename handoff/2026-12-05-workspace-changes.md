# AJAZZ 工作区变更记录

核对日期：2026-12-05。范围为 Orca 中接手的 AJAZZ `main` 工作区、现有代理的本地候选和已有发布回执。外层 `main` 尚无 Git 提交。内层 Hermes 主开发树 HEAD 为 `04be1bc06b`，含大量未提交及未跟踪文件。员工能力集成工作树基线为 `fdab1dee96`。这两个提交只标识各自源码基线，候选的补丁和产物另有记录。

## 后端框架与部署

| 范围 | 已确认的变化和状态 | 依据 |
| --- | --- | --- |
| 企业后端架构 | 继续使用 Python FastAPI、SQLAlchemy、PostgreSQL、Redis 和 Alembic。服务器 Compose 运行 API、PostgreSQL、Redis 和 Magpie 模型网关，生产 API 镜像以 Python 3.12 为基础。桌面 Hermes 本机运行 Agent、会话和工具。FastAPI 承担企业身份、员工授权、模型代理和企业能力发布。 | [后端维护入口](../ajazz/ajazz-ai-workbench/backend/README.md) · [服务器 Compose](../ajazz/ajazz-ai-workbench/deploy/server/compose.yaml) · [Hermes v2 交接](v2.md#3-系统结构) |
| 12 月 4 日源码归并 | 统一在 `ajazz/ajazz-ai-workbench/backend/` 开发、测试和构建。从实际生产 API 容器捕获运行文件，替换 10 个、补齐 8 个，含员工模型授权、配额及用量对账、工具续轮和流式结果、企业 Skill、公开网页工具 API。历史兼容候选冻结留档。本轮按生产快照重算本地运行文件摘要，51/51 相同，缺失和额外文件均为零。当前本地迁移最高为 `0005_merge_auth_and_skills`。归并回执在 Python 3.13 上通过 338 项，两项既有 Ruff 检查记录仍在。 | [归并记录](../ajazz/ajazz-ai-workbench/docs/backend-reconciliation-2026-12-04.md) · [逐文件清单](../ajazz/ajazz-ai-workbench/docs/backend-reconciliation-2026-12-04.json) |
| 12 月 5 日公司 Skill 候选 | 新增公司 Skill 按全员／部门发布、补充归属和发布审计，涉及管理员名册、Skill 的路由、契约、模型及迁移 `0006_company_skill_audience`。隔离候选在 Python 3.13.18 上完成迁移并通过 347 项，1 条依赖弃用警告。`0006` 仍在隔离候选和补丁中，维护目录的运行源码仍为 `0005` 基线。未见生产发布回执。 | [公司 Skill 工单](../development/employee-tool-capabilities/issues/02-fastapi-company-skill-release.md) · [候选补丁](../development/employee-tool-capabilities/verification-2026-12-05/02-fastapi/company-skills.patch) · [测试回执](../development/employee-tool-capabilities/verification-2026-12-05/02-fastapi/coordinator-final-347.log) |
| 生产与模型配置 | 12 月 4 日 09:59 UTC 的配置发布给已核验在职员工授权 33 个聊天模型，默认仍为 DeepSeek。API 与 Magpie 沿用原镜像，API 镜像摘要为 `sha256:74f2798c530bd1ecb529751b4943d979c2f5900d6b2cb5082b84f7a1244b2692`。当次新上游推理验证遭遇 TCP 超时。14:37 UTC 捕获 API 运行源码，14:52 UTC 最后留档的 API 与 Magpie 状态为 healthy。归并时服务器宿主磁盘源码与运行容器有 11 处差异或缺失。此次登记依据已有部署回执，未重新访问生产。 | [生产运行回读](../ajazz/ajazz-ai-workbench/docs/backend-reconciliation-2026-12-04.md#最终收尾) · Orca 事项「AJAZZ 后端与管理后台部署状态」 |
| 管理后台 | 本地 React 管理端 `frontend/admin-web` 有管理员会话及人员名册界面。新公司 Skill 后端有候选回执，完整 Tool／Skill／MCP 发布目录、管理 Web 和员工端联动分别验收。未见新管理后台上线回执。 | [名册页面](../ajazz/ajazz-ai-workbench/frontend/admin-web/src/EmployeesPage.tsx) · [企业目录接入工单](../development/employee-tool-capabilities/issues/04-managed-catalog-surfaces.md) |

## 桌面工作台与工具

- **钉钉启动和员工版设置。** 扫码后启动提速候选有 27 项桌面专项通过、1 项跳过。员工设置精简、中文技能名称和输入框模型短名候选有 106 项桌面专项通过。上述回执来自开发机或隔离环境，目标原生 Windows 上的真实钉钉、首屏到可发送时间及首条模型回复仍待现场回执。[登录专项](../development/employee-tool-capabilities/verification-2026-12-05/01-login/10-final-desktop.log) · [设置与模型标签专项](<$HOME/.claude/jobs/d81593df/tmp/employee-capabilities/ticket-09-10/evidence/final-targeted.log>)
- **公司工具和组件。** 工作区保留按需组件交付、跨会话检索与网页正文、多媒体、受管 MCP／个人 OAuth、浏览器与 Windows 桌面控制等工单和分项候选。`mcp-base` 已有本地组件包及 Windows 安装、测试用 stdio 连接和缓存复用回执。受管浏览器候选专项 7 项通过。真实供应商多媒体、员工 OAuth、原生 Windows 控制及管理员发布／撤回的组合验收仍缺完整交付回执。[规格](../development/employee-tool-capabilities/spec.md) · [MCP 装载回执](../development/employee-tool-capabilities/verification-2026-12-05/mcp-base/windows-component-verification.json) · [浏览器专项](<$HOME/.claude/jobs/d81593df/tmp/employee-capabilities/ticket-08/evidence/browser-final.log>)
- **GitHub 入口。** 现有代理在隔离候选中屏蔽员工版相关入口，涵盖连接器、产品外链和 PR/发布入口等桌面与 Electron 路径。已见 UI 与 Electron 构建产物、源码补丁和专项回执，15 个测试文件共 227 项通过。此证据覆盖候选，未见包含该变化的新员工 ZIP 及原生 Windows 验收回执。询问已发给现有代理，登记时代理仍在处理打包，最近工具状态曾显示本机 Docker 套接字权限错误，影响范围待代理确认。[候选补丁](<$HOME/.claude/jobs/d81593df/tmp/employee-capabilities/ticket-11/no-github/evidence/candidate.patch>) · [专项测试](<$HOME/.claude/jobs/d81593df/tmp/employee-capabilities/ticket-11/no-github/evidence/targeted.log>)
- **桌面全量失败留档。** 上次全量 Vitest 记录为 38 个测试文件失败、2,089 个通过、12 个跳过。测试用例口径为 53 失败、18,732 通过、70 跳过，另有 9 个套件级失败条目。逐条保留在 `desktop-failures.txt`，涉及打包与签名、更新交接、网关及 Python 桥接、macOS 文件系统与本地化等。按用户已给代理的要求，常规改动跑相关专项，逐项补全量失败。[失败清单](../development/employee-tool-capabilities/verification-2026-12-05/desktop-failures.txt) · [全量日志汇总](<$HOME/.claude/jobs/d81593df/tmp/employee-capabilities/ticket-09-10/evidence/desktop-full.log:4638>)

## Windows 现有包与交付边界

| 现有包 | 大小与 SHA-256 | 已有验收 |
| --- | --- | --- |
| [RC6 安装 ZIP]($HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC6-Install.zip) | 487,954,056 字节。`22c3ed548e455bcf0491104a869174835fb3887a6bf030c07fa5cff165e1d337` | Windows 11 ARM64 上运行 x64 成品，验证普通用户安装和模拟直连／代理流式聊天。[RC6 交接](../AGENT.md) |
| [RC6 Trim1 便携 ZIP]($HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC6-Trim1-Portable.zip) | 455,612,093 字节。`b500838814a4d7fa5cf1d0aa591b8f0d5fd235fbc4766cfe6b8a3f1b3642fd6c` | 移除 Vim 与 Git 离线手册，Windows 11 ARM64 上的 x64 运行时和文件工具冒烟通过。桌面扫码、聊天与原生 x64 验收待补。[瘦身与冒烟回执]($HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC6-Trim1-Portable.receipt.json) |

以上两个 ZIP 的 SHA-256 均在本轮重算。发布工单要求的新员工包需附正式 ZIP、摘要、组件清单和原生 Windows 10/11 x64 普通账号的真实登录、聊天与工具验收。[Windows 发布工单](../development/employee-tool-capabilities/issues/11-windows-native-release.md)
