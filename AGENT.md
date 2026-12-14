# AJAZZ AI 工作台交接

## AI 管理后台：固定开发路径

- **前端（React + TypeScript）：** `$HOME/Documents/New project/ajazz/ajazz-ai-workbench/frontend/admin-web/`。管理后台页面和前端测试在此开发；登录页沿用该目录的 `ai 管理后台-登录界面.png` 定稿。
- **后端（Python + FastAPI）：** `$HOME/Documents/New project/ajazz/ajazz-ai-workbench/backend/`。管理 API、业务逻辑、数据库迁移和后端测试在此开发；新增业务按 API → Service → Repository → Model 分层，见[后端架构导览](ajazz/ajazz-ai-workbench/backend/ARCHITECTURE.md)。

`zhihui-agent-platform` 和 `new-api` 只作参考，不是交付目录；不要另建前后端工程或在历史发布快照中开发。功能范围以[管理后台 MVP 规格](.scratch/ai-admin-mvp/spec.md)为准。接手开发时，先查看工单顺序、联调依赖和验收要求，见[开发交接与前端实施计划](.scratch/ai-admin-mvp/开发交接与前端实施计划.md)。

## AI 管理后台：当前验收交接 · 2026-12-14

- **本机验收**：[管理后台](https://127.0.0.1:20443/admin/) · [网关治理／脱敏观测](https://127.0.0.1:20443/admin/#/gateway) · [本机版本与验证回执](.scratch/ai-admin-mvp/本机验收入口.md)。本机使用隔离数据库和合成请求；不代表已发布生产。接手本轮代码时使用 `feat/ai-admin-mvp-accept-20261213` 及验收入口文档列出的工作树。根工作区 `main` 无提交；不要以根目录同名文件或历史发布目录作为本轮运行源码。
- **工单与勾选**：以[规格](.scratch/ai-admin-mvp/spec.md)、[统一验收清单](.scratch/ai-admin-mvp/统一验收清单.md)和[未收口工单](.scratch/ai-admin-mvp/未收口工单.md)为索引。已实现、隔离验过、目标验过分别记录。真实员工扫码暂停，管理员实际扫码独立验收；缺证据的目标项保留未勾选。下方 12 月 11 日的入口 404 为历史发布前记录。
- **员工与模型**：[22 钉钉部门](.scratch/ai-admin-mvp/issues/22-dingtalk-department.md)仅初始化新员工或补齐合格的待分配档案，人工修改优先；同企业同钉钉部门 ID 改名时同步名称。企业员工身份已核实但部门读取失败时，保留原部门或进入待分配。[23 首次登录默认组](.scratch/ai-admin-mvp/issues/23-first-login-default-model-group.md)只给新员工分配一次；后续可手动赋组或个人授权，由 [19](.scratch/ai-admin-mvp/issues/19-model-ui.md) 独立核对目标生效链路。
- **网关治理**：[24 界面稳定性](.scratch/ai-admin-mvp/issues/24-interface-stability.md)、[25 方案 B](.scratch/ai-admin-mvp/issues/25-gateway-governance.md)、[26 脱敏观测](.scratch/ai-admin-mvp/issues/26-magpie-masking-observation.md)。脱敏类型显示及 Magpie 原生脱敏词、前缀／正则规则见 [28](.scratch/ai-admin-mvp/issues/28-magpie-masking-settings.md)，超级管理员在既有数据脱敏页签保存到同一 Magpie，生产编辑开关默认关闭。维持一个固定渠道。脱敏观测走后台同源只读接口，包含流向筛选、可见时静默刷新和整行进入独立详情。普通管理员看遮盖详情，超管另可查厂商正文、按保留映射还原的请求及对照。搜索范围为公开元数据。交互和数据契约见[网关治理规格](.scratch/ai-admin-mvp/gateway-governance.md#magpie-脱敏观测)。
- **生产 Magpie 已上线（2026-12-14）**。在 OrcaTerm 启动本地转发 `Magpie Web 3430` 后用独立浏览器打开 [原生 Web](http://127.0.0.1:3430/)。两端只绑定回环，公网直连被拒，原 `41000` 网关和 API 已验。运维前读 [27 的访问、发布和回滚记录](.scratch/ai-admin-mvp/issues/27-magpie-native-web.md)及[部署 SOP](SOP/DEPLOY_SOP.md)。本批 `20261214-02` 须保留第二份环境文件及 Compose 覆盖，单独重建基础配置会关闭 Web。因启动输出含密钥，只有 Magpie 禁用了 Docker 日志采集。浏览器待管理员本人登录刷新。AJAZZ [05 生产只读契约](.scratch/ai-admin-mvp/issues/05-magpie-read.md)和 [26 双角色观测](.scratch/ai-admin-mvp/issues/26-magpie-masking-observation.md)仍独立验收。
- **AJAZZ 部署接入**：本轮加入默认关闭的管理员 PostgreSQL 权威选项及私有 Magpie reader。使用验收入口列出的集成工作树，阅读其 `deploy/server/README.md` 的启用条件。启用管理员权威前核实目标账号来源、既有角色和恢复路径。启用 reader 前核实目标 Magpie 为单企业专用并比对定制版契约。五服务演练用公开镜像与合成数据验证了只读路径；生产 3430 原生 Web 的既有发布与这两个选项分别管理。

## 钉钉扫码登录与服务器发布

2026 年 12 月 9 日，修复了部分在职员工通过钉钉身份核验后，因工作台名册未预登记而收到「本次登录未获授权」的问题。生产补丁已上线。 [服务器部署经验包](AJAZZ-服务器部署经验包-2026-12-09/README.md)

- **登录要求** 保留钉钉扫码 → 企业 HTTPS 回调核验 → 浏览器跳转本机 `127.0.0.1` 临时端口 → 客户端接收一次性授权码 → 向后端换票 → 加载档案和工作区、进入主页。工作台与管理后台共用 FastAPI 和 PostgreSQL。钉钉通讯录确认是本企业内部在职员工后，首次扫码自动在共享数据库建档，默认归入「待分配」；已有员工复用原档案和工作区。外部、其他企业、停用和挂起账号继续拒绝。建档事务提交后才签发授权码，换票时复查员工状态。 [登录回调源码](ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/workbench_auth.py)
- **已验收** 隔离环境的 339 项后端测试通过。生产已核对运行文件和服务镜像内的补丁、API 与 PostgreSQL、Redis 就绪，以及无参数的企业 HTTPS 回调可达。 [发布复盘](AJAZZ-服务器部署经验包-2026-12-09/发布复盘.md#验证范围)
- **员工部门归属** 接手扫码补齐或后台改部门时，读[管理后台规格与 22 工单](.scratch/ai-admin-mvp/spec.md#员工扫码自动获取部门)。真实员工扫码仍暂停；历史员工包的现场验收不列为当前待办。
- **下次发布与回滚** 磁盘 Compose 配置此前与运行容器不一致。常规构建前核对修复源码与生产配置是否进入正式构建来源；发布和回滚前先核对运行容器、镜像和备份，不直接用磁盘 Compose 重建现网。 [12 月 9 日发布操作手册](AJAZZ-服务器部署经验包-2026-12-09/发布操作手册.md)
- **授权与验收记录** 12 月 9 日登录补丁和 12 月 10 日 IP 切换的生产操作均已完成，已有授权不延伸到其他生产变更。用指定的测试账号、目录、网页和应用验收，由员工本人扫码。只记录时间、步骤和结果，省略员工身份、聊天正文、业务媒体、凭据、令牌和扫码参数。

### 生产公网 IP 切换 · 2026-12-10

- **已切换** 同一台实例的公网入口由 `previous-production.example.invalid` 换为 `production.example.invalid`。Nginx 已加载覆盖新 IP 的 HTTPS 证书，API 的钉钉回调为 `https://production.example.invalid/api/workbench/auth/callback`；登录逻辑和客户端本机 `127.0.0.1` 回调不变。用户报告已更新钉钉开放平台登记，未独立回读登记值。
- **已验证** 从 Mac 严格校验公网 HTTPS：无参数回调返回预期 `400`，授权入口返回 `302` 跳转钉钉且携带新 IP 回调。服务器只读检查确认 API 就绪、PostgreSQL 和 Redis 正常、证书续期定时器活跃。此结果只验证入口，不代表真实扫码通过。

### 管理入口与金额口径 · 2026-12-11

查现网镜像、服务和挂载时读[生产服务器简表](handoff/AJAZZ-生产服务器简表.md)。执行管理后台发布或回滚时读[生产管理后台发布与回滚](handoff/AJAZZ-生产管理后台发布与回滚.md)。

- **已核实公网边缘配置** 在已连接的 OrcaTerm `ubuntu` Shell 内检查 `ajazz-ip-edge` 的 Nginx 生效配置。`/api/workbench/` 和两个指定的 `/model/v1/` 入口转发至 `127.0.0.1:8000`。`/admin/` 与 `/api/admin/` 未配置，落入默认 404。Mac 公网 HTTPS 复查证实管理页面、会话、名册和模型目录均返回 HTML 404。无参数钉钉回调仍返回预期 JSON 400。
- **已核实 API 缺项** `ajazz-shared-server-api-1` 的回环端口为 `127.0.0.1:8000`。该端口上的 `/api/v1/health/ready` 返回 200，PostgreSQL 和 Redis 均就绪。直连 `/api/admin/auth/me` 与 `/api/admin/employees` 返回 JSON `503 admin_not_configured`，四项 `ADMIN_` 登录及企业配置均为空。直连 `/api/admin/models` 返回 FastAPI JSON 404，需要发布包含模型目录与分配路由的 API 镜像。生产库当前 Alembic 版本为 `0005_merge_auth_and_skills`，已确认 `employees` 和 `enterprise_identities` 存在，至少有一条已核验身份绑定，尚无 `usage_calls` 表。运行镜像的 OpenAPI 不包含管理模型路由。
- **生产目录与 IP 运维状态** 运行 API 的 Compose 标签指向 `/opt/ajazz/ajazz-ai-workbench/deploy/server/compose.yaml`，应用代码随镜像提供，网关配置从 `/etc/ajazz-server/` 只读挂载。磁盘工程目录未发现 `.git`、模型管理路由文件或管理前端 `dist/index.html`。运行的 `ajazz-ip-edge` 从 `/etc/ajazz-tls/edge.conf` 只读挂载 Nginx 配置，并从 `/etc/ajazz-tls/` 挂载证书目录。API 和边缘容器的当前挂载未引用本次清单里的历史发布、临时或备份目录。`ajazz-ip-renew.timer` 活跃，12 月 11 日最近一次续期服务退出码为 0。上次 IP 切换临时单元在 12 月 10 日留下退出码 1，当前新 IP 的 TLS 校验、边缘就绪和空参数回调均正常。
- **生产发布与验收** 获得独立发布授权后，先核对现网 API 镜像、数据库迁移和备份，准备版本匹配的 API 与后台静态产物。通过生产私有配置启用管理员登录，`ADMIN_ENTERPRISE_ID` 必须匹配工作台现有 `DINGTALK_CORP_ID`。发布后台静态产物时使用 Vite `--base=/admin/`，使资源落在 `/admin/assets/`。HTTPS 边缘托管 `/admin/` 并按原路径转发 `/api/admin/` 到同一个工作台 API。核对 Redis 网关策略、部门模型上限及模型授权写开关的切换条件。员工扫码与部门归属的现行验收条件见管理后台规格及 22 工单；此处为 12 月 11 日发布前只读记录。 [现网发布与回滚](AJAZZ-服务器部署经验包-2026-12-09/发布操作手册.md) · [网关策略发布要求](ajazz/ajazz-ai-workbench/deploy/server/README.md#deployment-policy-contract)
- **服务器运维入口** 沿用已验证的 OrcaTerm 会话，操作范围以[部署 SOP](SOP/DEPLOY_SOP.md)为准。
- **前端基准** 「模型管理、网关治理、Skill 管理、系统管理」沿用 v3。「用量详情」沿用 v2 的消耗分布与调用分析，两图均在个人消耗明细之前，按模型或部门切换，使用调用账本中的内部估算金额和已派发请求数。模型授权受部门上限约束。本机 HTTPS 已检查两种维度、图表模式、数据表和 390px 页面布局。隔离后端已用同一条集成测试走通模拟钉钉首次扫码、管理员查看「已核验」档案、转入授权部门、分配模型、再次扫码复用同一档案与工作台读取已分配模型。后端全量 511 项和前端浏览器回归均通过。 [扫码与模型授权集成测试](ajazz/ajazz-ai-workbench/backend/tests/test_admin_mvp_integration.py)
- **已确认的金额口径** 员工和部门使用内部估算 USD，非财务结算。按调用发生时生效的模型输入／输出单价逐笔计价，保存金额和价格版本；未知用量或价格单列未计价笔数，不填零。员工按稳定 ID、部门按调用时归属聚合，可下钻到同一批调用。Magpie 网关总额独立展示，不按比例分摊。本地已验证价格快照和管理接口；旧调用不回填，本轮未配置生产费率。 [费率与迁移顺序](ajazz/ajazz-ai-workbench/deploy/server/README.md#internal-usage-estimates)

## Windows 原生工具与聊天附件

本节及下方 RC4／RC5／RC6 记录仅供历史版本追溯。2026-12-13 用户已将旧员工包现场验收、聊天附件正文核查、旧 Employee 历史迁移及 Mac OpenSSH／DBeaver 排查移出当前待办；历史记录中的未覆盖项不自动转为当前管理后台验收任务。

### 历史员工便携测试包 · 2026-12-10

发给测试同事的是 [AJAZZ-Workbench-Employee-2026.12.10.zip]($HOME/AJAZZ安装包/AJAZZ-Workbench-Employee-2026.12.10.zip)。解压到 Windows 本地新目录，用普通用户运行 `AJAZZWorkbench.exe`。


| 交接项            | 记录                                                                                                                                                                                                                          |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 当前成品           | `454,232,310` 字节，SHA-256 `7d1d212a1b69c4251d89b10302b30d1e22b383bdfee2f11f503f0b156d2da697`，EXE 未签名                                                                                                                         |
| 本次变更           | 逐项比较 27,500 个 ZIP 条目，只有 `resources/enterprise/config.json` 中的 `api_origin` 改为 `https://production.example.invalid`；其他文件内容不变。                                                                                                            |
| 直接基线（12 月 9 日） | [Hermes Parity Fix 便携 ZIP]($HOME/AJAZZ安装包/AJAZZ-Workbench-Employee-2026.12.09-Hermes-Parity-Fix-Windows-x64-Portable.zip)，SHA-256 `cb88311830b6e8895327c7fed4b006b4a04c6b439f2f41ef751d5455a0c71250`。该包仅为旧 IP 的历史基线。 |
| 12 月 9 日构建基线   | 同目录的 `AJAZZ-Workbench-Employee-2026.12.09-Native-Tools-Combined-Test-030957a4-Employee-Identity-Fix-Windows-x64-Portable.zip`，SHA-256 `d5d7e2ca0b8a2f37cb8451a9f6ec62e60119d977ca235024b4c28cba5bf9f58b`                    |
| 12 月 9 日修复源码   | `$HOME/Documents/employee-native-tools-private/integration`，分支 `fix/employee-hermes-parity`。打包时修复仍在工作区，分支 HEAD `bedf0a7d` 是修复前的版本。                                                                                   |


**保留的 12 月 9 日修复：**


| 修复项        | 员工端预期行为                                                                        |
| ---------- | ------------------------------------------------------------------------------ |
| 1. 本地项目文件夹 | 从默认视图新建项目时，选择器从已有目录打开。选中的普通本机目录可用于项目和会话，重登后保留默认目录。授权归当前员工。                     |
| 2. 个人设置    | 可修改界面模式、终端字体、恢复上次会话、消息反应和应用内提示等个人偏好。企业凭据和受管配置仍受权限控制。                           |
| 3. 高级审批模式  | “手动”“智能”“关闭”按当前配置档保存并生效。员工终端仍要求针对具体命令确认。                                       |
| 4. 模型名称    | 输入框和两个选择器显示 `chat-gpt-6.1-sol` 等短名。同名路由可区分，模型选择、请求和授权使用完整 ID。                  |
| 5. 拒绝命令    | 拒绝后结束本轮，跳过尚未执行的同批调用。隔离回归中，单条和批量拒绝后的执行器调用均为 0，模型各请求 1 次。员工下一轮明确重试并授权后，命令执行 1 次。 |
| 6. 空会话页    | “新建会话”和快捷键打开空白草稿，焦点回到主输入框。先前聚焦的机器人会话不会接收新草稿的首条消息。                              |
| 7. 技能与工具   | 按当前配置档查看和管理个人技能、切换获准的工具集。企业签名目录和本机组件就绪检查继续生效。                                  |


**12 月 9 日基线验证。** 该构建通过 418 项桌面测试、65 项后端测试、11 项启动器测试、TypeScript 类型检查和全部 22 项仓库检查，并实测两个随包轻量组件可离线恢复。12 月 10 日只校验地址变更与包内容，未重跑整套桌面测试。[本机临时打包回执](/private/tmp/ajazz-parity-delivery-o0fi19th/portable-receipt.json)

**12 月 9 日 Windows 验证范围。** Windows 11 26H2 ARM64（build 26300.9974）使用 x64 仿真运行该日解压成品。普通用户通过实际网关创建并回读项目，逐档写入并读回三种审批模式，两次初始化后保留项目与审批选择。拒绝写入命令后，测试文件未生成。历史兼容检查在原包与修复包上均复现同样的 9 项失败，其中一项缺少 `existing_settings_probe.py`。[Windows 离线回执](/private/tmp/ajazz-parity-delivery-o0fi19th/windows-qa.log) · [原包对照](/private/tmp/ajazz-parity-final-ayd7k_3b/runtime-control.log) · [候选包对照](/private/tmp/ajazz-parity-final-ayd7k_3b/runtime-legacy-final.log)

组件分发按既有需求执行，轻量组件随包，重型依赖在登录后从 NAS 自动准备，管理员下发 Skill 与插件留待后续。旧包材料供追溯：[原生工具规格](.scratch/employee-native-tools/spec.md) · [历史候选记录](.scratch/employee-native-tools/progress.md)。

## RC6 安装版 · 2026-12-04

**12 月 4 日交付的 Windows x64 安装版为 RC6。** 退出旧版，解压 `AJAZZ-Workbench-x64-Lite-RC6-Install.zip`，双击 `AJAZZ-Setup-RC6.exe`。之后从开始菜单的“AJAZZ 工作台 RC6”打开。员工无需管理员权限或另装 Python。RC5 的安装包和便携包均保留。各版共用原员工数据目录。

## RC6 网关提速便携候选包 · 2026-12-07

- **Windows x64 ZIP 路径** `$HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-Employee-2026.12.07-RC6-Gateway-Fix-Windows-x64-Portable.zip`
- **SHA-256** `647b1414a2181e6a39b4c1bd48016125b8f030e61b021239a21fbf9fbadf8489`
- **验收状态** 在 macOS Electron 对照中，模拟 Hermes 公共插件目录延迟 50 秒，从工作区确认到可发送由 60.4 秒降至 6.4 秒，两版均收到首条回复。该便携候选包尚未部署，Windows 实机验收待完成。[启动工单](development/employee-tool-capabilities/issues/01-dingtalk-workbench-startup.md)

## RC6 登录后发消息重试

用户在另一台 Win11 上看到 `Operation interrupted: retrying API call after error (retry 2/3)`。`agent/turn_api_error.py` 和 `agent/turn_recovery.py` 显示，该文字记录了一次模型请求失败后在退避等待期间收到中断。现场首个 API 错误仍待该机日志确认。若再现，记录本地时间，在员工工作区 `logs/errors.log` 中找同一时段第一条 `API call failed`。只记录时间、`error_type` 和可见的 HTTP 状态码，省略消息、员工标识和凭据。

隔离 Windows 11 ARM64 普通账号运行 x64 成品的对照证实了一个客户端原因。RC5 的桌面登录、档案和模型授权经系统代理成功，模型推理客户端却固定直连。对同一条模拟消息，携带有效授权的流式请求到达直连监听器，被要求走代理的测试服务拒绝（HTTP 403）。RC6 在 `hermes_cli/workbench/policy.py::inference_client` 为同步与异步客户端查询当前 Windows 用户对目标聊天地址的系统代理，用选出的路径发请求。系统查询只接收公开 URL，Python 客户端继续校验目标、模型、TLS 和员工授权。直连与手工系统代理两组都观察到流式回复的首段和完整回复。原机真实模型、PAC 和带认证的代理仍待验证。

- RC6 安装 ZIP 为 `$HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC6-Install.zip`，487,954,056 字节，未签名，SHA-256 为 `22c3ed548e455bcf0491104a869174835fb3887a6bf030c07fa5cff165e1d337`。相对 RC5 的 28,424 个应用文件只变更了策略源码。安装后回读该文件摘要与通过聊天验收的候选一致。
- 聊天回执位于 `$HOME/Downloads/ajazz-chat-e2e-aNiv1WIS/` 的 `control/proxy.json`、`accept/direct.json` 和 `accept/proxy.json`。安装回执为 `$HOME/Downloads/ajazz-rc6-install-qa-h616m5pj/receipt.json`。非管理员从共享路径初装及重复安装均退出 0；开始菜单目标为本地 RC6，登录按钮可见。模拟 RC5 和员工数据标记保留。
- 策略专项在开发机上 14 项通过，2 项 Windows 专用测试跳过。Windows 代理端到端回执另列如上。企业模型回环专项通过。全仓 22 项中 7 项失败，与 RC5 基线一致，最终报告未指向本次安装器、策略源码或对应测试。

## 交付物与验收依据


| 项目                   | 位置或校验值                                                                                                                                                                                                                                                                                                        |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| RC5 安装版回退 ZIP        | `$HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC5-Install.zip`，486,802,568 字节，SHA-256 为 `a18b4e1c60ec31a1d9f0ae88aa6cc1e4ebfbdf4d70421584278bda30ddf0e55c`。未签名。                                                                                                             |
| 安装版普通用户回执            | `$HOME/Downloads/ajazz-qa-install-zzNmxBH8/receipt.json`、`gate.png`、`cleanup.json`。Windows 11 26H2 ARM64 build 26300.9974，Session 0，运行 x64 成品。从共享目录无参数初装耗时 75 秒，安装器启动本地工作台及登录子进程。核对开始菜单目标和工作目录后从该目标再次启动，截得可见的“使用钉钉登录”按钮。重复安装耗时 111 秒，保留测试标记文件、EXE 时间戳，无残留暂存目录。测试结束后已清理一次性账号及 profile。此回执只覆盖该历史批次的仿真环境。 |
| RC5 便携 ZIP           | `$HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-x64-Lite-RC5.zip`                                                                                                                                                                                                                      |
| RC5 大小与 SHA-256      | `486,792,153` 字节，低于 `500,000,000` 字节的下载上限；`23fdebf7a522bd771c889e54cd1e7435803fe77fbe377d472e1fa09e5b51d484`。解压后占用另计。                                                                                                                                                                                         |
| RC5 Windows 回执与截图    | `$HOME/Downloads/ajazz-net-share-jt5g56yq/`。`direct.json` 和 `proxy.json` 记录接口、主窗和网关结果，`install.json` 记录受测 ZIP 摘要。                                                                                                                                                                                      |
| RC4 回退包              | 同一交付目录的 `AJAZZ-Workbench-x64-Lite-RC4.zip`，`486,790,802` 字节，SHA-256 为 `1ab8cc8d5fa08b87431ce1375dff32d2345aab859cc57857de8e20d9bf63a410`。本机已运行的 RC4 在 `%USERPROFILE%\AppData\Local\Programs\AJAZZ-Workbench-x64-Lite-RC4\AJAZZWorkbench.exe`。                                                                |
| 签名                   | RC5 和 RC4 都是未签名测试版，陌生机器可能提示“未知发布者”。                                                                                                                                                                                                                                                                           |
| RC4 最终 Windows 回执与截图 | `$HOME/Downloads/ajazz-qa-accept-hltko4vm/receipt.json`，截图在同目录。                                                                                                                                                                                                                                        |
| 源码                   | `$HOME/Documents/New project/ajazz/hermes`，分支 `main` 有未提交的企业版改动。单独检出 `04be1bc06b` 无法还原交付包。开发前读仓库的 `AGENTS.md`。                                                                                                                                                                                         |


**回退时按 ZIP 文件名和摘要识别版本。** 同一下载目录的 `AJAZZ-Workbench-x64-Lite-RC3.zip` 保留原版，SHA-256 为 `7c36b08939f599dcba0dfa00ac7cfa55641e80aa11d845cb4bf9eb489f5f0084`。旁边同名的**已解压目录**按用户要求换过 RC4 入口。相对原 RC3 ZIP，RC4 的 30,629 个条目中只有 `AJAZZWorkbench.exe`、`resources/app.asar` 和 `TEST-README-zh.txt` 的内容变化，生产企业服务地址沿用 RC3 配置。

## RC5 修复了什么：扫码后换码连接超时

**故障发生在五步登录流程的第 5 步开头。** 前四步是桌面发起登录、员工钉钉扫码、企业后端核验身份并签发一次性码、浏览器将码交回本机 `127.0.0.1`。第 5 步由桌面主进程调用 `POST /api/workbench/auth/exchange` 换取员工会话，调用 `GET /api/workbench/me` 读取档案并在启动前再核验一次，然后调用 `POST /model/v1/session` 获取模型授权，准备工作区、启动员工网关并打开 Hermes 主界面。

**现场证据（12 月 4 日，UU 故障机）。** RC4 的 EXE 和 ASAR 摘要均匹配。扫码浏览器退出约 9.9 秒后，同一个主进程再次打开本地登录页，原因记录为 `gate:login_generic`。该机浏览器可通过 Windows 系统代理访问企业服务，而 RC4 桌面端调用内嵌 Node 的全局 `fetch` 时尝试直连。在同一个 EXE 上，以相同的无凭据请求对照，得到以下结果：


| 接口及测试输入                                    | RC4 默认路径                               | 显式使用该机系统代理        |
| ------------------------------------------ | -------------------------------------- | ----------------- |
| `POST /api/workbench/auth/exchange`，空 JSON | 10.73 秒连接超时（`UND_ERR_CONNECT_TIMEOUT`） | 2.08 秒收到 HTTP 400 |
| `GET /api/workbench/me`，无员工凭据              | 10.62 秒连接超时（同一错误）                      | 0.43 秒收到 HTTP 401 |


400 和 401 是这两个测试输入的预期响应，证明通过代理可以连到服务。另经 OrcaTerm 比对运行中的 `ajazz-shared-server-api-1` 与本地发布候选 `ajazz-ai-workbench/.scratch/v2-backend-release/compatibility-candidate`，登录路由、模型授权路由、会话存储、换码数据契约、应用入口五个文件的 SHA-256 均一致。开发副本中的换码、会话签发和 `/me` 函数也与候选一致。现场证据支持修客户端网络路径；生产入口关闭访问日志，无法逐条回放当次真实扫码。

**RC5 的改动。** `hermes/enterprise-workbench/desktop/auth.cjs` 是企业请求的共用入口。Windows 分支改用新增的 `windows-request.cjs`，通过系统自带的 Windows PowerShell 5.1 和 .NET `HttpWebRequest`，由 `GetSystemWebProxy()` 按当前 Windows 用户对目标地址的设置选择代理或直连。这覆盖换码、两次 `/me`、模型会话授权、心跳和注销。回环地址直连；授权数据经标准输入的私有管道传递，继续校验 TLS 证书并禁止自动重定向。`hermes/apps/desktop/electron-builder.config.cjs` 已将新模块列入员工版构建。相对冻结的 RC4，ZIP 中仅 `resources/app.asar` 和 `AJAZZWorkbench.exe` 变化，EXE 更新的是 ASAR 完整性摘要与 PE 校验和。此次修复无需部署后端或调整云防火墙。

**成品验收。** 在 Windows 11 ARM64 上运行发布的 x64 EXE，使用隔离账号和模拟企业 HTTPS 服务。同一代理设置下，RC4 浏览器走代理，随后桌面换码却命中直连端，被测试服务按设计拒绝；RC5 换码、两次 `/me` 和模型授权全部经代理返回 200。关闭代理后，RC5 也全部直连成功。两组都实际进入 Hermes 主界面，聊天输入框可见，员工网关在运行；正常关窗后注销成功，网关退出。直连组还验证了模拟模型的流式回复。

**RC5 验收边界。** `/model/v1/session` 成功只证明取得模型授权，不代表后续推理可用。该历史批次未覆盖代理下的实际模型回复、真实钉钉账号或 PAC 自动代理配置，不作为当前验收任务。

## RC5 共享目录启动弹窗与本地安装入口

截图 #11 发生在员工点击“使用钉钉登录”之前。用户指定的已解压目录内 28,424 个普通文件与冻结的便携 ZIP 逐一相同。在同一台 Parallels Windows 11 ARM64 上分别从 `\\Mac\Home\Downloads` 和 Windows 本地含中文、空格的目录启动相同程序，覆盖主程序和独立登录子窗口。共享路径两组均出现 Chromium `GPU process launch failed: error_code=18`；独立子窗口退出码 1，未显示登录页。两组本地路径都显示了登录页。该阶段尚未发起授权。入口对登录窗口启动异常也弹出“无法完成钉钉登录”的通用提示，容易误判为扫码后的网络故障。

安装入口源码在 `hermes/enterprise-workbench/installer/`。员工解压安装版 ZIP，双击唯一的 `AJAZZ-Setup-RC5.exe`。安装器在当前用户的本地固定磁盘上校验并展开原 RC5，默认安装路径为 `%LOCALAPPDATA%\AJAZZ\RC5`，开始菜单项为“AJAZZ 工作台 RC5”。员工会话仍归 `%LOCALAPPDATA%\Enterprise Workbench`。安装包内嵌 ZIP 摘要与上表的便携版一致，登录后的应用行为可对照前节回执。原便携版从共享目录直接运行仍可复现。构建方式及 Windows 验收步骤见 `hermes/enterprise-workbench/WINDOWS.md`。

## RC4 登录流程与历史实测

双击图标 → 显示原版 AJAZZ 本地登录页 → 员工手动点击“使用钉钉登录” → 独立浏览器打开钉钉扫码页 → 员工验证成功后自动进入原 AI 工作台。直接关闭本地登录页会退出；在点击前，工作台不会请求企业授权或启动员工网关。


| 场景                   | 观察结果与范围                                                                                                                                                                                                                                                                                    |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| RC4 发布包专项验收          | Windows 11 ARM64 build 26300 运行发布的 x64 EXE，使用隔离员工账号和回环企业接口。三次启动均在点击前等待超过 5 秒，授权请求为零。一次直接关闭；另两次点击后分别完成换码、模型授权、流式聊天、注销和网关退出。首个候选包因登录子进程误把标准输入关闭当作父进程退出而失败。终版改查父进程是否存活。                                                                                                                       |
| 本机 Parallels，真实员工工作区 | 同一个 RC4 从 `\\Mac\Home\Downloads` 共享目录启动时在授权前失败，登录窗口诊断记录了 `GPU process launch failed: error_code=18`。放到 C 盘后已进入员工首页，看到原会话列表且网关存活。这次通过更换运行位置恢复使用，ZIP 未重新打包；共享路径直接启动仍有问题。本次实测到进入工作区为止，生产模型回复待验。                                                                                               |
| UU 远端，二维码出现前失败       | Windows 11 25H2 AMD64 build 26200.9974。浏览器访问企业授权入口报 `ERR_CONNECTION_RESET`。直连测试约 10 秒超时，`HTTP=000`；走本机代理时收到 `CONNECT 200`，随后 TLS 被重置。北京时间 2026-12-03 18:24:53 起，直连对照中客户端 WLAN 发出 4 个 SYN，未见匹配回包；同期服务器网卡见入站 SYN 并发出 SYN-ACK。握手回程中断的具体位置仍待定位。云防火墙已放行 TCP 443，入口 Nginx 关闭访问日志，容器日志为空不能证明请求未到。 |


**若员工已扫码却进不了首页**，先记录失败时间和最后成功的环节。浏览器显示“登录结果已收到”只证明回环 `/callback` 收到结果。随后依次核对桌面调用 `/api/workbench/auth/exchange`、`/api/workbench/me`、启动前再次核验工作区、`/model/v1/session`、本地员工 profile 准备和受管网关启动。12 月 3 日记录的 UU 故障发生在二维码出现之前；12 月 4 日 RC5 针对的是扫码后桌面换码超时。此前指定的旧包没有独立复现或核实报错窗口的进程路径，无法归因给旧包。登录实现见 `hermes/enterprise-workbench/desktop/` 下的 `windows-entry.mjs`、`login/window.cjs`、`auth.cjs` 和 `workbench.cjs`。

## 轻量包、机器人与历史数据

- **瘦身依据。** 完整 RC1 ZIP 为 1,443,028,956 字节。Lite 随包保留便携 CPython 3.14.9 x64、TLS、SQLite，以及文件读写和搜索所需的 Git/Bash、ripgrep、uv。早期约 313 MB 的试包能显示界面，但实际文件操作缺 Bash，因此放弃。RC2/RC3 回归覆盖文件写入、读回和公开信息搜索。11 个可选补充包按固定摘要恢复，尚无公共下载服务。RC3 还为未选择统计偏好的员工关闭了输入框上方的统计提示，保留员工已明确设置的偏好。
- **已有 `cc` 与新机器人。** 历史 BotFix 修复了切换 `cc` 时的 `Gateway absent (ensure_failed)`。同一员工工作区使用一个受管网关，按机器人的 profile 路由。机器人历史定位依赖该 profile 中标题恰为 `Bot Chat` 的会话，查询须包含隐藏会话。BotFix 的隔离 Windows 验收覆盖已有 `cc` 续聊、新机器人收到回复，以及员工 A → B → A 的历史隔离。历史包为下载目录下的 `1.zip`，Windows 回执在 `$HOME/Downloads/botfix-qa-Z0SOSW/r2-pass.json`。
- **授权恢复。** 较早版本已修复同一员工重新扫码后草稿丢失，以及授权失效时误提示填写个人 API Key。macOS Electron 测过普通聊天与机器人草稿恢复。历史服务端修复涉及连续追问的 `400 unsupported_message` 和旧推理凭据的 `401 invalid_token`；会话心跳为 600 秒，滚动空闲期为 1800 秒。

## 旧版安装与仓库检查

下列 RC5 安装与仓库检查仅供历史追溯，不列为当前验收任务。

**安装版检查（12 月 4 日）。** `enterprise-workbench/installer/build.py` 的 Ruff 与 Windows footguns 检查通过。桌面 `windows.test.cjs` 和 `session.test.cjs` 在开发机上共 6 项通过。构建脚本已为编译器调用加上 600 秒超时。重跑全仓 `scripts/check` 后，22 项中仍有 7 项失败，与下文的 RC5 基线相同，最终输出没有指向 `enterprise-workbench/installer/` 的条目。

**仓库检查历史。** RC5 登录专项通过。RC5 构建时全仓 `scripts/check` 的 22 项中有 7 项失败（`no-tmp`、`profile-create-entry`、`profile-archives`、`backend-imports`、`blob-size`、`ruff`、`health`），输出未指向上述 RC5 登录改动。BotFix 时 `scripts/check` 的 22 项有 6 项失败（`no-tmp`、`profile-create-entry`、`profile-archives`、`backend-imports`、`blob-size`、`health`）。Python 全量套件当时未跑完，macOS 的 `tests/hermes_cli/test_profiles_run_elsewhere.py::test_a_marker_for_a_link_is_seen_when_the_folders_time_does_not_move` 曾在目录大小前置断言失败。RC4 专项回执仅覆盖上表所列范围。Python 测试入口为 `hermes/scripts/run_tests.sh`。