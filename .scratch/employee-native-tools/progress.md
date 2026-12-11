# 进度总览：员工工作台原生工具补齐

更新：2026-12-09　｜　集成分支：`integration/employee-native-tools`（`bedf0a7d`）

## Windows x64 组合测试包

- **当前候选**：`$HOME/Downloads/AJAZZ-AI-Workbench-Windows-EXE/AJAZZ-Workbench-Employee-2026.12.09-Native-Tools-Combined-Test-030957a4-Employee-Identity-Fix-Windows-x64-Portable.zip`
- **大小**：`454228506` 字节（小于 `500000000` 字节）
- **SHA-256**：`d5d7e2ca0b8a2f37cb8451a9f6ec62e60119d977ca235024b4c28cba5bf9f58b`
- **来源**：封存 RC6 Classic 与 12 号扩展回调组合树 `030957a487c44449b2b711a0e1c1b9b331240d7a`，另将 Electron 员工身份构建修复写入临时 Git tree `0a297fb3df22724ef9affc64dbd94228ee66b199`。该临时 tree 不是提交；没有移动集成分支或新增合入。这个 ZIP 取代下方先前同源、但缺员工 main/preload 身份的组合候选。
- **本机组件根因与修复**：renderer 是员工版，但 Electron bundler 仅按 RC6 stamp 的 `payload: bundled` 派生 Hermes bundled appId，导致 main 不注册员工组件 IPC、preload 不暴露 `employeeComponents` bridge。bundler 现在支持显式员工版构建，并使用 RC6 原包核实的 `local.ajazz.employeeworkbench` 身份。实际 ZIP 的 `electron-main.mjs` 与 `electron-preload.js` 均含员工 appId 及 `employee:components:list` 通道，且不含 `com.nousresearch.hermes-bundled`。
- **本轮已验证**：新包独立 CRC 检查 27499 个 ZIP 条目无错误；app.asar、Electron main/preload 的 SHA-256 与构建回执逐项匹配；ZIP 成品 SHA-256 与构建回执一致。员工与普通 Hermes 构建的 preload bundler 回归共 **7 项通过**；Electron TypeScript 检查及 bundler／测试脚本 ESLint 通过。打包构建退出 `0`，内部归档校验通过。旧候选路径仍保留为：`AJAZZ-Workbench-Employee-2026.12.09-Native-Tools-Combined-Test-030957a4-Windows-x64-Portable.zip`，SHA-256 `1a664a8f89901d695486a2b64c396c364e8ec4d1df74428c92252a293b42ef4b`；不要再用于本机组件验收。
- **包内／包外**：随包有 MCP 基础和网络语音两个轻量包。Node、Chromium、Windows 桌面驱动三个重包不内嵌；企业下载后端、NAS 配置和凭据也不随包。组件显示就绪不等于工具已经成功执行。
- **Windows 预验（2026-12-09）**：Parallels 来宾为 Windows 11 `26H2 / 26300.9974 / ARM64`，运行 x64 仿真，不是 Windows 原生 x64 验收系统。候选 ZIP 在下载目录的独立 staging 副本 hash 与上列一致，解压至新目录 `C:\AJTL`。包内 `CHECK-WINDOWS.cmd --no-pause` 通过：EXE SHA-256 `C096E34E533952E2629BB94698EDA52CD4E39749D69A56A5DF11877398DEF93E`，随包 CPython `3.14.9`、SQLite、TLS 可加载；诊断明确警告 ARM64 仿真不等于 native x64，签名状态为 `NotSigned`。通过 `Restore-Components.cmd` 从 NAS 只读下载后建立的本机 `Components/employee-windows-x64-v1` staging 安装 Node、Chromium、CUA driver，三者 verify 均为 `OK`；安装并 verify 两个包内轻量组件 MCP Base 和 Network Voice 也为 `OK`。以隔离 `LOCALAPPDATA=C:\AJTL\preflight-local` 启动候选，实际看到 AJAZZ 登录窗口；未点击登录，因此没有登录真实员工账号或发起企业 API 请求。组件 UI 和 browser_exec 必须在已授权员工会话中呈现／执行；缺少合成测试账号／会话，且不可用包内所指的生产企业 API，所以这两项与浏览器回环任务仍未端到端验证。没有更改 VM 设置、Windows 安全配置或 NAS 内容；该 VM 结果不代替原生 x64 验收。
- **用途与限制**：测试候选仅供测试目录。当前候选包经过离线校验、Windows ARM64 仿真预启动与组件安装预验，但不是正式验收或生产发布。

## 工单状态

「包内」描述该 ZIP；「集成状态」描述源码分支。两者都不等于员工已能使用或工单已经关闭。下表勾选数来自现有工单，未勾选的 Windows 验收保持不变。

| 工单 | 集成状态 | 测试包包含情况与剩余工作 |
|---|---|---|
| [01 中文工具集与个人开关](issues/01-toolset-switches.md) | 已合入 · 3/4 | 包内；待核对 Windows 提示、重启后设置和实际调用限制。 |
| [02 本地文件](issues/02-local-files.md) | 已合入 · 3/4 | 包内；用选定测试目录验增删改查和越界拒绝，不等重包。 |
| [03 模型终端与手动终端](issues/03-terminal.md) | 已合入 · 1/4 | 包内；待用普通 Windows 账号验证真实工作目录、输出、失败退出码、手动终端及拒绝结果。 |
| [04 后台进程](issues/04-background-processes.md) | 已合入 · 3/4 | 包内；待实测启动、状态、输出和停止。 |
| [05 随包 Python](issues/05-python.md) | 已合入 · 3/4 | 包内；待验证新包的 Windows x64 本机执行。 |
| [06 追问与待办](issues/06-clarify-todos.md) | 已合入 · 3/4 | 包内；待走 Windows 员工交互。 |
| [07 文档读取](issues/07-document-reading.md) | 分支已提交，未合入 | 候选在包内；待合入门禁、Windows 测试文档验收。 |
| [08 记忆、技能与历史](issues/08-memory-skills-history.md) | 分支已提交，未合入 | 候选在包内；待验证本员工作用域及读取，不能迁移历史。 |
| [09 网页搜索与正文](issues/09-web-retrieval.md) | 分支已提交，未合入 | 候选在包内；搜索是通用工具，不走发布／撤回；正文提取另验公司服务配置与授权。 |
| [10 委派与定时](issues/10-delegation-scheduling.md) | 分支已提交，未合入 | 候选在包内；关闭工具组阻止通过该组新建，不暂停旧任务；显示仍「已启用」的任务数，不冒称正在执行。待验测试任务和实际提示。 |
| [11 任务看板](issues/11-kanban.md) | 分支已提交，未合入 | 候选在包内；待验 Windows 测试看板和会话归属。 |
| [12 桌面回调](issues/12-desktop-callbacks.md) | 扩展候选，未合入 | 包内含反应、小型工作区纯文本预览打开／关闭、可见终端读取／收起、项目移动及受限界面回调。候选独立回归桌面 204 通过，Python 197 通过、1 跳过；没有组合包的 Windows PTY 或界面验收。未开放项见下。 |
| [13 外部连接与消息](issues/13-external-connections.md) | 分支已提交，未合入 | 候选在包内；员工界面使用经验证的钉钉身份，不显示原生 Nous Portal；待真实测试账号核对。Discord 预留。 |
| [14 轻量组件和设置页](issues/14-local-components.md) | 已合入 · 3/4 | 两个轻量包已通过离线归档校验；Windows 干净环境验证「设置 → 本机组件」、就绪与重试仍待做。 |
| [15 NAS 重包准备](issues/15-nas-download.md) | 修复候选，未合入 | 桌面下载入口在包内；独立企业后端候选须另部署。临时鉴权服务／HTTPS 夹具 58 通过；Electron 23、组件状态 UI 4、启动器 4、归档启动器 1 通过。已修重登录复验、坏本地包、头前掉线清理、DB 连接占用及 query 拒绝；另有 ACL 缺口。新 5001 网页入口已通，File Station 未验证。 |
| [16 受控浏览器](issues/16-managed-browser.md) | 已审候选，未合入 | 包内有任务专属浏览器路由及锁定 Python 依赖；须本地校验通过的 Node／Chromium、默认沙箱和员工授权。候选专项 425 通过、14 跳过；旧包 ARM64 虚拟机仿真预验不能替代新版员工链路。 |
| [17 Windows 电脑操作](issues/17-windows-desktop.md) | 只读候选，未合入 | 包内仅指定窗口元数据观察和已批准的标准 Edit 读取；需满足版本、目标、当前查看者及焦点／授权条件。候选回归 312 通过、3 平台跳过，另有确定失败的光标用例；**不是可用的通用电脑控制**。 |
| [18 图片提问](issues/18-image-questions.md) | 分支已提交，未合入 | 候选在包内；真实测试模型、权限和额度待验。 |
| [19 短视频提问](issues/19-video-questions.md) | 本轮预留 | 不启用、不勾选；保留媒体 v1 合同。 |
| [20 文字生图](issues/20-image-generation.md) | 分支已提交，未合入 | 候选在包内；真实 Magpie 和 PNG 回读待验。视频生成、语音转写与合成不视为已接入。 |

## 未完成：需要开发或补齐自动化门禁

- [ ] **17｜未实现**：控件更改、通用鼠标／键盘、截图、窗口激活。现有驱动未证明目标及停止状态能一直核对到 Windows／应用实际处理结束，所以没有开放这些能力。
- [ ] **17｜已知失败**：标准 Unicode Win32 Edit 在 `GUI_CARETBLINKING` 正常置位时可能被误拒。独立重现 1 失败、17 通过，修复不在本包；这不是仅欠手测。
- [ ] **15｜已知缺口**：Windows ACL 允许读取文件元数据但不允许读同名本地 ZIP 时，可能报访问失败、不转企业来源。普通哈希损坏的回退与重试已修，不能用其测试外推 ACL 场景。
- [ ] **12｜未开放**：预览正文读取、预览操作／标注、窗口下层读取及无批准来源的目录安装。`setup_beat` 仅为应用内欢迎提示，不是完整首次设置或试用。手动收起终端不终止 PTY；需在实机核对。
- [ ] **组合门禁／正式合入**：`test_final_settings_ticket_contract` 依赖仓外缺失的 `existing_settings_probe.py`；未伪造替代、删除断言或报全绿。12 扩大桌面回归的 `preview-pane.test.tsx` 外链断言在干净基线也失败。需补齐设置门禁、核对最终组合回归和评审，再处理 07–13、15–18、20 正式合入；打包不等于合入。

## 待实测：测试账号／测试应用，不操作生产数据

- [ ] **NAS**：本机对用户新提供的 HTTPS `5001` 入口确认 TLS 证书与主机名校验通过（`TLS_VERIFY=0`）、网页与 DSM API Info 均 `HTTP 200`。File Station 只读登录成功；在 `/HermesAgent` 的相关子目录发现 `/HermesAgent/emplyee-windows-x64-v1`（NAS 目录拼写如此）。按候选清单逐个下载到独立临时目录、未解压；Node `43,958,949` 字节、Chromium `208,342,865` 字节、CUA 驱动 `31,088,354` 字节，三者 SHA-256 均与包内清单匹配且 ZIP CRC 均通过。会话 logout 返回 HTTP 200；没有上传、覆盖或删除 NAS 文件。此前旧入口的 `403` 不代表新地址。新地址只涉及后端 `COMPONENT_NAS_ORIGIN`，没有改企业服务配置、部署或重启，不需要为了改入口重打客户端。
- [ ] **Windows 基础**：Windows 10 22H2 与 Windows 11 原生 x64，记录实际系统、包哈希和权限；验证选定目录的文件任务、模型／手动终端、后台进程、随包 Python、追问和待办。此前 Parallels Windows 11 26H2 ARM64 的 x64 仿真只对旧单票包提供预验。
- [ ] **钉钉与组件**：用测试员工扫码，验证身份展示、重包后台自动准备、无 NAS 凭据输入、组件状态与重试；NAS 慢或不可用时，本机文件任务能继续。区分授权过期与额度不足，分别提示联系管理员。
- [ ] **浏览器**：可信组件就绪后在默认沙箱中访问测试站，核对导航、填表、对话框、允许／拒绝、停止和接管。停止等待不等于撤回已发出的动作，不能重发；组件就绪与上述结果分别记证据。
- [ ] **桌面及回调**：只验 17 的已授权只读范围（包括已知光标误拒），不把鼠标键盘列入本包手测；12 核对正确会话／窗口、文档预览、收起终端后进程仍运行，以及项目移动只在发起回合成功结束后发生。
- [ ] **外部服务**：用测试数据分别验证 07–11、13、18、20 的适用员工流程；真实模型端验图片提问、生图、权限和额度。记录截图或日志前去除员工身份、聊天正文、原始业务媒体、凭据、令牌和扫码参数。

**本轮预留，不算已实现**：19 短视频提问、Discord、管理员下发 Skill／插件、员工从 NAS 安装目录内容、未接入的媒体能力。不开公共目录或回退到 GitHub；不迁移员工历史，不恢复暂停的定时任务。没有提交推送、生产部署或生产数据变更。
