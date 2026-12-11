# Hermes v2 开发说明与交接记录

更新日期：2026-12-02。

本文用于后续在本仓库继续开发：记录 v2 是什么、改哪份源码、如何启动、哪些能力已具备，以及哪些事项仍需验收。以下以当前源码为准；历史测试结果不代表生产上线验收。代码持续变化时，优先按文件和组件名定位，旧聊天记录中的行号可能变化。

## 1. 后续开发目标

当前目标是以用户已经认可的 v2 桌面布局为基础，在外层增加钉钉企业身份准入，授权通过后自动进入工作台。保留工作台现有布局、聊天、机器人、项目、文件、Skill、模型选择等行为，优先复用原实现。

后续修改遵循以下分工：

- 企业业务放在登录启动器与平台后端；聊天组件不承担钉钉身份验证。
- 本机 Hermes 负责模型回合、工具、文件、会话和长期记忆。公司服务器负责身份、准入、工作区标识和企业 Skill 分配。
- 新能力先复用现有工具、服务提供方和插件，不另写一套聊天引擎或工具分发器。
- “保留当前 v2”与“恢复完整 Hermes 默认能力”需要区分：当前 v2 本身已有员工导航筛选和工具白名单，不能把它描述为完整默认工具配置。

## 2. 工作目录与版本基线

### 唯一开发目录

```text
$HOME/Documents/New project/ajazz/hermes
```

2026-12-02 先将原 `hermes-agent` 工作目录改名为 `hermes`，随后按用户要求整体移入外层 `ajazz/`。源码、依赖、Git、构建产物、本文和未提交修改一起保留。后续企业工作台开发统一放在 `ajazz/` 下，现有源码在其中的 `hermes/` 仓库内继续维护。

```text
$HOME/Documents/New project/hermes       -> ajazz/hermes
$HOME/Documents/New project/hermes-agent -> hermes
```

两个旧路径均为兼容符号链接，最终指向 `ajazz/hermes`，供已有绝对路径配置继续访问；后续开发使用新路径。仓库根目录还有一个名为 `hermes` 的可执行文件，它是 CLI 启动入口，与外层同名项目文件夹不同。

### 其他副本

| 位置 | 用途 |
|---|---|
| `$HOME/Desktop/File/hermes-enterprise-2` | 原先解压的 v2 交付源码，是独立副本；修改本仓库不会同步到那里 |
| 上述目录中的 `二开入口/` | 分类导航，18 个相对链接加 `先看这里.md`；编辑链接目标会改该解压副本，单独复制导航不能运行 |
| `$HOME/Desktop/File/hermes-enterprise` | 较早的 v1 解压副本 |
| `$HOME/Downloads/hj/ajazz-ai-workbench` | 其他 Agent 开发的独立 AJAZZ 项目，本仓库的改动不会同步到那里 |
| 本仓库 `apps/workbench-service/` | 早期本机验证服务，不是最终企业后端 |
| 本仓库 `ajazz/`、`hermes-agent/` | 整理时发现的空目录，不是当前工作台源码入口 |

实际开发时不要在以上副本间混用“修改目录”和“运行目录”。

### 当前基线与交付包

本次编写时 Git HEAD 为 `04be1bc06ba9fb3a7326679b0036bb65daaeda85`。v2 和企业接入包含未提交修改及未跟踪目录，单独拿这个提交不能还原完整交付。本次文档任务没有提交或推送。

历史源码包位于 `enterprise-workbench/release/`：

| 文件 | 含义 |
|---|---|
| `hermes-enterprise-source.tar.gz` | v1，较早的独立登录窗口版 |
| `hermes-enterprise-source-v2-artifacts.tar.gz` | v2，保留原生“产物”导航，仍有自定义登录窗口 |
| `hermes-enterprise-source-v2-dingtalk-auto.tar.gz` | v2 的钉钉官方授权、自动进入版本 |

它们都是源码包，不是已签名的 macOS 安装包。当前工作树中的 `enterprise-workbench/desktop/main.cjs` 已采用官方授权后自动进入流程。旧的 `index.html`、`style.css`、`renderer.js`、`preload.cjs` 若仍存在，是旧登录窗口遗留文件，当前 `main.cjs` 不加载它们。

“v1/v2”是本次企业交付的叫法，和界面显示的上游 Hermes 版本号不同。核对 v2 可查看员工构建下的侧栏白名单是否包含 `artifacts`。机器人头像颜色、形状和消息预览会随配置及会话变化，不能据此判断版本；此前核对 v1/v2 的机器人插件源码一致。

## 3. 系统结构

| 部分 | 源码 | 运行位置与职责 |
|---|---|---|
| 工作台前端 | `apps/desktop/src/` | 员工电脑；React/TypeScript 界面 |
| Electron 宿主 | `apps/desktop/electron/` | 员工电脑；原生窗口、文件与系统桥接、后端生命周期 |
| 登录启动器 | `enterprise-workbench/desktop/` | 员工电脑；发起浏览器授权、接收回调、启动员工工作区 |
| 平台后端 | `enterprise-workbench/server/` | 公司服务器；FastAPI、SQLAlchemy、PostgreSQL、Docker Compose |
| 员工运行时接入 | `enterprise-workbench/runtime/`、`scripts/workbench/` | 员工电脑；工作区目录、企业 Skill 投影、profile 配置与启动 |
| 本机 Agent | `run_agent.py`、`agent/`、`tools/`、`gateway/`、`tui_gateway/`、`persistence/` | 员工电脑；模型和工具调用、会话、文件与状态 |

服务器按 4 核、16 GB、小团队试点方向设计；服务器不承载所有员工的聊天 Agent 或本机文件处理。这是部署判断，尚无并发压测承诺。

`Electron.app` 是运行宿主。Hermes 源码在 `apps/desktop/`，编译产物在 `apps/desktop/dist/`。复制依赖目录中的 `Electron.app` 本身不会带走整套 Hermes 应用。开发时使用锁定的工作区 Electron，不要混用 `/Applications/Hermes Agent Canary.app`。

## 4. 桌面源码地图

本节所有路径相对 `$HOME/Documents/New project/ajazz/hermes`。

### 4.1 工作台、左侧栏、项目与网关

| 内容 | 文件与定位名 |
|---|---|
| React 挂载入口 | `apps/desktop/src/main.tsx` |
| 聊天页面 | `apps/desktop/src/app/chat/index.tsx` |
| 左侧导航、会话列表、项目分组 | `apps/desktop/src/app/chat/sidebar/index.tsx`，`ChatSidebar`、`navItems` |
| 左下角 Profile 方块和叠层图标 | `apps/desktop/src/app/chat/sidebar/profile-switcher.tsx`，`ProfileRail` |
| 网关连接切换菜单 | `apps/desktop/src/app/chat/sidebar/connection-switcher.tsx` |
| 底部“后端 就绪”状态及菜单 | `apps/desktop/src/app/shell/hooks/use-statusbar-items.tsx` |
| 侧栏分组和筛选菜单 | `apps/desktop/src/app/chat/sidebar/filter-menu.tsx` |
| 创建项目弹窗 | `apps/desktop/src/app/chat/sidebar/project-dialog.tsx` |
| 项目操作菜单 | `apps/desktop/src/app/chat/sidebar/projects/project-menu.tsx` |
| 默认简洁/高级模式 | `apps/desktop/src/store/interface-mode.ts` |
| 页面路由 | `apps/desktop/src/app/routes.ts` |

员工版默认导航为“新建会话、技能与工具、产物”。当前普通会话列表标题旁的 `＋` 用于新建会话；切换分组为“项目”后，项目概览中的 `＋` 调用 `openProjectCreate()`。进入具体项目后标题操作会变化，因此不能因普通会话视图没有固定“新建项目”按钮就判断项目功能已删除。

### 4.2 输入框、模型、推理强度和发送

| 内容 | 文件与定位名 |
|---|---|
| 输入栏总体布局、富文本输入和表单提交 | `apps/desktop/src/app/chat/composer/index.tsx`，`ChatBar` |
| 模型、推理强度、语音、发送按钮排列 | `apps/desktop/src/app/chat/composer/controls.tsx`，`ComposerControls` |
| 模型名称和下拉触发按钮 | `apps/desktop/src/app/chat/composer/model-pill.tsx`，`ModelPill` |
| 模型下拉菜单内容 | `apps/desktop/src/app/shell/model-menu-panel.tsx` |
| 模型菜单控制逻辑 | `apps/desktop/src/app/shell/use-model-menu-controller.ts` |
| `Med` 等推理强度按钮与菜单 | `apps/desktop/src/app/chat/composer/reasoning-pill.tsx`，`ReasoningPill` |
| 草稿、附件、排队和发送处理 | `apps/desktop/src/app/chat/composer/hooks/use-composer-submit.ts` |
| 向会话网关提交消息 | `apps/desktop/src/app/session/hooks/use-prompt-actions/submit.ts`，搜索 `prompt.submit` |

`Med` 是推理强度，不会增加联网权限。空输入状态的黑色波形是语音入口；发送按钮按输入及会话状态切换显示。紧凑布局可能合并或隐藏独立控件。

### 4.3 机器人、右键菜单、群聊与定时任务

模块目录：`apps/desktop/src/plugins/hermes-bots/`。

| 内容 | 文件与定位名 |
|---|---|
| 页签、面板与空会话扩展注册 | `plugin.tsx` |
| 左侧机器人名单 | `roster-pane.tsx`，`BotsPane` |
| 每行头像、名称、状态和预览 | `bot-row.tsx`，`BotRow` |
| 单个机器人右键菜单 | `bot-row.tsx`，`BotRow` 中的 `ContextMenuContent` |
| 群聊右键菜单 | `bot-row.tsx`，`GroupRow` 中的 `ContextMenuContent` |
| 中央大头像、机器人名称、欢迎文案 | `chat-empty.tsx`，`BotChatEmpty` |
| 头像绘制 | `avatar.tsx`，`BotFace` |
| 名单标题旁 `＋` 菜单 | `roster-pane-toolbar.tsx` |
| 创建机器人 | `create-dialog.tsx`，`CreateAgentDialog` |
| 机器人编辑 | `edit-profile-dialog.tsx` |
| 机器人私聊 | `canonical-chat.ts` |
| 群聊界面 | `canonical-group-workspace.tsx`、`group-chat-view.tsx` |
| 定时任务面板与创建弹窗 | `cron.tsx`，`RoutinesPane`、`CreateRoutineDialog` |

截图里的 `Validation` 或 `Employee` 是当前 profile 对应的显示名称。中央大标题随所选机器人变化。机器人模式里的定时任务面板仍可出现，即使员工版主导航没有单独的定时任务按钮。

定时任务后端入口为 `gateway/session_cron.py`、`cron/jobs.py`、`cron/scheduler_tick.py`、`cron/scheduler_delivery.py`。面板显示、任务落库、到点执行和结果送达要分别验收。

### 4.4 右侧 FILES 与产物页

| 内容 | 文件与定位名 |
|---|---|
| 右侧文件面板及标题工具栏 | `apps/desktop/src/app/right-sidebar/index.tsx`，`RightSidebarPane`、`FilesystemTab` |
| 文件树、文件行、目录缩进 | `apps/desktop/src/app/right-sidebar/files/tree.tsx`，`ProjectTree`、`ProjectTreeRow` |
| 目录加载、展开、刷新 | `apps/desktop/src/app/right-sidebar/files/use-project-tree.ts` |
| 目录读取与 gitignore 过滤 | `apps/desktop/src/app/right-sidebar/files/ipc.ts` |
| 显示忽略文件的项目偏好 | `apps/desktop/src/app/right-sidebar/files/prefs.ts` |
| 文件面板注册与预览回调 | `apps/desktop/src/app/contrib/panes.tsx` |
| 原生“产物”页面 | `apps/desktop/src/app/artifacts/index.tsx` |
| 会话产物提取 | `apps/desktop/src/app/artifacts/artifact-utils.ts` |

右侧 FILES 展示工作目录中的真实文件；“产物”页从本机网关可见的近期会话消息中识别图片、文件与链接。两者数据来源不同。“产物”不是工作区全盘扫描，也没有因此把文件上传到公司服务器。

### 4.5 技能与工具

模块目录：`apps/desktop/src/app/capabilities/`。

| 内容 | 相对该模块的文件 |
|---|---|
| 页面入口与页签 | `index.tsx`，`CapabilitiesView` |
| 已安装技能列表、详情、数据 | `skills/skills-tab.tsx`、`skills/skill-detail.tsx`、`skills/skills-data.ts` |
| 技能目录/市场 | `catalog/skill-catalog.tsx` |
| 工具集列表、详情、数据 | `toolsets/toolsets-tab.tsx`、`toolsets/toolset-detail.tsx`、`toolsets/toolsets-data.ts` |
| 连接器和工具 | `connectors/connectors-tab.tsx` |
| MCP 配置编辑 | `mcp/mcp-editor.tsx` |
| 插件列表 | `plugins/plugins-tab.tsx` |
| 页面样式 | `ui/page.css` |

## 5. 本机 Agent 与实际工具范围

| 职责 | 源码入口 |
|---|---|
| Agent facade | `run_agent.py` 的 `AIAgent` |
| 模型回合 | `agent/conversation_loop.py`、`agent/turn_*.py` |
| 工具分发与注册 | `model_tools.py` 的 `handle_function_call`、`tools/registry.py` |
| 工具集 | `toolsets.py` |
| 文件读写 | `tools/file_tools.py` |
| Skill 使用与维护 | `tools/skills_tool.py`、`tools/skill_manager_tool.py` |
| 长期偏好 | `tools/memory_tool.py`、`agent/memory_manager.py` |
| 会话与桌面协议 | `gateway/session_controls.py`、`tui_gateway/contracts/sessions.py`、`apps/shared/` |
| 本地历史 | `persistence/sqlite/conversation/` |
| 模型服务适配 | `providers/` |

复用 Agent 时保留完整 Hermes runtime、配置与依赖锁文件。仅复制 `agent/` 或上述某一个工具文件不能组成独立可运行项目。

员工版当前策略在 `scripts/workbench/validation_profile.py`：

```python
ALLOWED = ("file", "skills", "memory")
```

启动时写入 CLI 工具集选择及 `no_mcp`，并核对 GUI 最终提供给模型的工具名。历史验证的 8 个工具是 `read_file`、`write_file`、`patch`、`search_files`、`skills_list`、`skill_view`、`skill_manage`、`memory`。

因此以下实现虽然保留在源码中，员工模型默认不能直接使用：

| 能力 | 现有实现与接入方向 |
|---|---|
| 搜索与网页正文 | `tools/web_tools.py`、`plugins/web/`；选择 `search` 或 `web` 并配置可用提供方 |
| 终端与进程 | `tools/terminal_tool.py`、`tools/process_registry.py`；选择 `terminal`，保留审批和工作目录约束 |
| 视觉理解 | `tools/vision_tools.py`；选择 `vision`，配置满足运行条件的视觉模型 |
| MCP | `tools/mcp_tool_discovery.py`、`tools/mcp_tool_registration.py`；配置 `mcp_servers`，同步调整 `no_mcp` 和预期工具校验 |
| 消息平台 | `plugins/platforms/`，钉钉在 `plugins/platforms/dingtalk/`；配置适配器和凭据，验证实际收发 |

实时天气查询失败，常见原因就是没有搜索或天气数据工具。模型 API 能联网收发消息不等于模型可以主动搜索网页。用真实工具调用记录、数据来源和时间验收。

不要通过单独手改生成的 config.yaml 来长期开放能力，下一次启动可能被策略覆盖。改生成策略和对应验证，再新建会话；不热改已有会话工具表，保护缓存前缀。

## 6. 钉钉登录与企业服务

### 当前调用链

```text
enterprise-workbench/desktop/main.cjs
  -> Workbench.runEmployeeSession()
  -> auth.cjs：系统浏览器授权 + 回环回调 + PKCE
  -> 企业服务 /auth/exchange、/me
  -> Workbench.enter() 再次在线核对 workspace_id
  -> runtime/start-macos.sh
  -> runtime/workspace.py：企业 Skill 投影与本机互斥锁
  -> scripts/workbench/launch-macos.sh --employee ...
  -> Hermes 原生工作台
```

授权失败或无成功回调时，当前桌面监听最多两分钟，再显示系统“重试/退出”对话框。退出原生工作台后清除内存会话，尝试撤销企业 token，随后启动器结束。异常占用不能按时间老旧就自动删除；先确认对应进程已完全退出。

### 服务端文件

- `enterprise-workbench/server/workbench/api.py`：HTTP 接口。
- `enterprise-workbench/server/workbench/dingtalk.py`：钉钉授权 URL 与身份查询。
- `enterprise-workbench/server/workbench/store.py`：员工、一次性授权码、会话、Skill 业务。
- `enterprise-workbench/server/workbench/schema.sql`：数据库表。
- `enterprise-workbench/server/workbench/cli.py`：管理员登记与分配。
- `enterprise-workbench/server/compose.yaml`：API、数据库和初始化部署。

协议是 `/auth/start` → 钉钉官方授权页 → 固定 HTTPS `/auth/callback` → 本机随机端口 `/callback` → `/auth/exchange` → `/me`，退出使用 `/auth/logout`。

当前准入规则是“钉钉企业匹配 + 管理员预登记的 unionId”，不会自动允许企业所有员工，也不会在首次登录自动开户。若决定改成全员准入，需修改服务端开户规则并测试稳定 UUID、并发首次登录和拒绝路径。

当前实现仅把企业 token 保留在启动器内存；应用密钥只在服务端。不要把企业 Bearer、钉钉 token 或密钥交给 Hermes 子进程和模型。系统浏览器可能保留钉钉登录态，换人时须确认当前账号。

企业登录与钉钉聊天机器人是两条接入链。登录成功不代表已经配置群聊收发。

## 7. 数据位置与概念

生产员工启动的默认布局：

```text
~/Library/Application Support/Enterprise Workbench/
├── tools/
└── workspaces/<workspace-UUID>/
    ├── files/                         员工默认工作目录
    ├── hermes/profiles/employee/       个人配置、Skill、记忆和会话
    ├── desktop/                       桌面状态
    ├── company-skills/<内容摘要>/      公司分配的 SKILL.md 版本
    └── user/                          隔离启动使用的 HOME
```

公司分配的 Skill 按摘要形成完整版本，在进入工作台时选择活动目录，不覆盖个人 Skill。撤销改变下次进入后的发现结果，不会擦除已经下载的历史文本。本版企业分发的是有界的说明型 `SKILL.md`，不是任意可执行脚本包。

- `workspace_id`：平台给员工的稳定业务标识。
- Profile：本机个人配置、能力和数据作用域。
- Session：可恢复的单次对话。
- `cwd`：相对文件路径的起点；不是操作系统沙箱。

配置和路径代码使用 `get_hermes_home()`，不能硬编码默认个人目录。同一 macOS 账号下的多个业务目录不构成强文件隔离。已打开的 Agent 不会因平台会话过期或断网自动关闭。

## 8. 构建与启动

### 8.1 准备和重编员工版

在项目根目录执行。按仓库 PM 流程使用锁定的 Node、pnpm、Python，先绑定隔离目录；不要用裸 pip/uv 修改 Hermes 环境。

```bash
cd "$HOME/Documents/New project/ajazz/hermes"
bash
export HERMES_HOME="$HOME/hermes-workbench-build"
export HERMES_RUNTIME_DIR="$HERMES_HOME/tools"
source ./activate
bash enterprise-workbench/build-desktop.sh
```

该脚本使用 `VITE_WORKBENCH_EDITION=employee`，输出到 `apps/desktop/dist/`。修改 `src/` 后必须重编；移动项目目录后也应重编一次，以刷新可能记录旧绝对路径的构建信息。旧路径兼容链接目前仍保留。

### 8.2 只预览工作台，不走企业认证

```bash
cd "$HOME/Documents/New project/ajazz/hermes"
bash scripts/workbench/launch-macos.sh --check
bash scripts/workbench/launch-macos.sh
```

该入口使用 `~/Library/Application Support/Hermes Validation/`，profile 为 `validation`；第一次准备会同步 PM 环境，可能需要网络。`--check` 验证策略与目录，不启动模型。该路径适合 UI 预览，不代表通过企业认证，也不代表真实模型可用。不要把它作为企业认证上线验收。

### 8.3 验证钉钉登录后自动进入

企业后端已配置并可用后：

```bash
cd "$HOME/Documents/New project/ajazz/hermes"
cp enterprise-workbench/desktop/config.example.json enterprise-workbench/desktop/config.local.json
# 在本机编辑副本：api_origin 填公司服务的纯 HTTPS origin。
bash enterprise-workbench/desktop/launch-macos.sh "$PWD/enterprise-workbench/desktop/config.local.json"
```

配置中的 `.invalid` 是占位符。客户端不保存应用密钥。后端部署与管理员登记遵循 `enterprise-workbench/server/README.md`，使用自己的钉钉应用、企业、HTTPS 回调和测试员工。

之前位于 `/private/tmp/employee-workbench-e2e.GsASOY/` 的演示驱动与测试模型环境已经不存在，不可依赖它们作为正式启动入口。操作系统中的后台任务也可能在会话结束时停止，不能因历史“已启动”消息认定当前仍运行。

## 9. 验证记录与后续验收

### 历史已执行的验证

- v2 侧栏产物项先有失败回归，再修复；侧栏、产物页面和文件打开相关 3 个文件共 49 项测试通过，员工版构建完成。
- 曾实际打开原生 v2，展示演示图片、Markdown 文件和链接；后来也多次打开隔离的 validation 工作区。
- 桌面控制器的 5 项测试、后端的 8 项离线测试和桌面/FastAPI 跨端协议检查曾通过。自动进入改动后再次通过桌面测试和跨端检查。
- 跨端检查使用真实本机 HTTP/FastAPI，钉钉上游及最终 GUI 子进程为替身。
- 曾执行隔离 PostgreSQL 17 的 SQL smoke；不等于生产 SQLAlchemy/psycopg 驱动和完整 Compose API 镜像联调。

本次仅核对源码、路径和文档，没有重新运行以上测试或登录真实企业。

### 对应命令

在锁定 Node/pnpm 和适当 Python 测试环境中执行：

```bash
node --test enterprise-workbench/desktop/test/*.test.cjs
python3 enterprise-workbench/runtime/verify.py
python3 enterprise-workbench/checks/desktop_api.py
pnpm --dir apps/desktop exec vitest run src/app/chat/sidebar/chat-sidebar.integration.test.tsx src/app/artifacts/index.test.ts src/app/artifacts/remote-open.test.tsx
```

服务端 Python 测试通过 `scripts/run_tests.sh`，具体参数见 `enterprise-workbench/server/README.md`。跨端检查需要 FastAPI、httpx、uvicorn 等测试依赖，不能假设系统 Python 已安装。适当变更后按仓库要求运行 `python scripts/check`。

### 尚需目标环境确认

1. 自己企业的真实钉钉授权、企业归属、预登记员工和拒绝样本。
2. 生产数据库驱动、Compose 镜像、TLS 域名及数据库备份恢复。
3. 两名员工分别进入稳定 UUID，对话、Skill、文件目录互不串用。
4. 真实模型发送、取消、重启恢复和各新增工具的真实调用。
5. 定时任务实际触发与结果送达、目标消息平台实际收发。
6. 安装包签名、公证、升级与目标设备验收；当前企业启动链只覆盖 macOS。

## 10. 接手开发的约定

1. 从本仓库根目录及对应区域 `AGENTS.md` 开始；桌面修改还需读 `apps/desktop/src/AGENTS.md`、`apps/desktop/DESIGN.md`。
2. 用户已认可 v2 布局，企业认证优先通过外层接入实现。恢复工具或改导航前，明确会改变哪些现有行为。
3. 不因 UI 里存在按钮就声称后端和模型能力已经接通；按实际工具表、API 和执行结果验证。
4. 保护每会话提示缓存：不在对话中重建 system prompt、热切工具或重载记忆；能力配置变更默认下个会话生效。
5. 核对 `git status`，保留既有未提交修改；没有用户要求就不提交、不推送、不覆盖已有交付包。
6. `enterprise-workbench/export_source.py` 从 Git HEAD 加显式覆盖清单导出，不会自动打包所有未提交文件。新增源码或文档要更新清单或提交后再导出，并核对压缩包。本次新增的 `v2.md` 尚未加入该清单，也不在历史源码包中。
7. 需要原生预览时，确认运行的是本仓库 `apps/desktop` 和预期 profile，避免改桌面副本却运行开发仓库，或误开 Canary。

后续若决定取消员工能力精简、改成企业全员自动开户、调整默认模型或支持 Windows，在完成相应实现与验收后同步更新本文。
