# 企业 AI 工作台 · macOS 二次开发版

这是可运行、可修改的源码交付。公司部署一个轻量控制服务；员工在 macOS 桌面登录，打开自己的 Hermes 工作区。不是依赖此前 `/tmp` 验证环境的演示页面，也不是签名安装包。仓库的 `apps/workbench-service/` 如存在，是早期单机验证项目；**企业版不要启动它，不要把它暴露到公网**。

## 从哪里开始改

| 目录（相对仓库根） | 负责什么 | 常见二次开发 |
|---|---|---|
| `enterprise-workbench/server/` | FastAPI、SQLAlchemy、PostgreSQL、Docker Compose | 企业身份与准入规则、管理员命令、工作区/Skill 数据表 |
| `enterprise-workbench/desktop/` | 系统浏览器钉钉官方登录，Electron 启动器自动进入员工工作区 | 企业服务地址、登录回调、重试和原生工作台启动 |
| `enterprise-workbench/runtime/` + `scripts/workbench/` | 将 `/me` 中的工作区 UUID 映射为独立目录，准备企业 Skill，并启动 Hermes | 默认目录、工具白名单、Skill 同步 |
| `apps/desktop/src/`、`apps/desktop/electron/` | 真正的 Hermes 聊天、会话、项目文件、记忆界面和原生桥接 | `app/chat/sidebar/index.tsx` 侧栏、`store/interface-mode.ts` 默认显示模式；改完重编 |
| `agent/`、`gateway/`、`tools/` | 原版 Python Agent 与工具 | 与上游一起维护；一般的企业业务不必更改这些目录 |

**v2（保留产物）**：员工构建默认简洁模式，左侧主导航保留「新建会话」「技能与工具」「产物」。点击「产物」打开 Hermes 原生 `/artifacts` 页面，可按全部、图片、文件、链接查看近期会话中识别出的产物并刷新。它不扫描整个工作目录，也不上传公司服务器。消息平台与定时任务仍不在员工主导航中；不是删除所有上游路由。服务端 API 才是企业身份的权威。升级范围和验收步骤见 [给接手 Agent 的说明](AGENT-HANDOFF-v2.md)。

## 1. 公司服务器

参考 [`server/README.md`](server/README.md) 完成以下步骤：

1. 管理员建立钉钉企业内部应用，配置登录权限、可用范围和固定 HTTPS 回调 `https://你的域名/auth/callback`。这里使用的是**员工身份登录**，不是群机器人 Webhook。
2. 在服务端从 `server/.env.example` 建立私有 `.env`，填写企业 ID、应用 ID、应用密钥、数据库口令和 HTTPS Origin。密钥不放入桌面端，也不要发到聊天或仓库。
3. 在 `enterprise-workbench/server/` 执行 `docker compose up -d --build`。默认 API 只监听服务器 `127.0.0.1:8766`。在同机已有的 HTTPS 反向代理上映射该域名到这个端口，禁用回调查询串日志，对登录入口配置限速；不发布 PostgreSQL 端口。初始化任务只执行一次后退出。
4. 用管理员 CLI 登记已核实的员工 unionId 并分配 Skill。**同企业未登记的员工也不能登录**。对外没有可匿名改分配的管理接口。当前为单企业单应用模式，数据库不要复用于另一家企业。

**资源判断：** 常驻服务为 API 和 PostgreSQL，不托管聊天网关、不解析员工文件、不做模型推理。4 核 / 16 GB 适合作为小团队试点起点，不是经过压测的并发承诺。重点监控 API 延迟、数据库连接、卷增长以及备份。首版不需要 Redis、消息队列、向量库或 GPU；数据库卷和备份需由运维持久化。

## 2. 构建、启动员工桌面（macOS）

在完整源码根目录，准备 Xcode Command Line Tools，按 [`package-management.md`](../website/docs/reference/package-management.md#developer-workflow) 用 Bash 准备上游锁定的依赖。示例：

```bash
bash
export HERMES_HOME="$HOME/hermes-workbench-build"
export HERMES_RUNTIME_DIR="$HERMES_HOME/tools"
source ./activate
bash enterprise-workbench/build-desktop.sh
cp enterprise-workbench/desktop/config.example.json enterprise-workbench/desktop/config.local.json
# 编辑 config.local.json：api_origin 为公司的 HTTPS Origin，无路径、无凭据。
bash enterprise-workbench/desktop/launch-macos.sh "$PWD/enterprise-workbench/desktop/config.local.json"
```

`build-desktop.sh` 生成 `apps/desktop/dist/` 原生构建（在该 checkout 替换常规 Desktop 的构建产物，不删除上游源码）。调用锁定 Electron，不用已安装的 Canary。源码版依赖安装/首启需要网络和磁盘；生产镜像与客户端离线包需另行锁定、签名和分发。初次进入工作台时，**模型连接另行配置**；钉钉凭据不是模型 API Key。模型账号、额度及模型供应商数据策略由公司确定。

启动应用后，系统浏览器打开钉钉官方授权页。员工完成授权后，桌面端通过本机一次性回调核验身份，读取最新分配，自动打开员工的原生工作台。完整交互及异常退出处理见 [`desktop/README.md`](desktop/README.md)。

## 3. 数据实际落在哪里

- **公司服务器：** 员工准入、默认 workspace UUID、分配的说明型 `SKILL.md`、短期登录状态。没有员工文件或聊天内容的上传接口。本版不支持分发可执行脚本包；发布内容由管理员审核。
- **员工机器：** `~/Library/Application Support/Enterprise Workbench/workspaces/<UUID>/files/` 是默认工作目录；同级 `hermes/profiles/employee/` 保存本机个人 Skill、记忆和会话，`desktop/` 保存该员工窗口的状态。企业分配的 Skill 另存 `company-skills/<版本摘要>/`，不覆盖个人 Skill。新会话工具范围为文件、Skill 和 Memory（8 个实际模型工具）。
- **同步时机：** 每次「进入工作台」都重新请求服务端 `/me`。撤销在下次进入后改变活动 Skill 集，不热改正在运行的对话。旧文本、已读历史以及已下载的旧版本不会远程擦除。固定 `cwd` **不是**操作系统文件沙箱。
- **安全边界：** 钉钉应用密钥只在服务端；一次性登录码由桌面进程用 PKCE 换取短期会话。平台会话令牌不传给模型或 Hermes 子进程。员工目录区分业务身份，但不能抵御拥有相同 OS 账号的本机操作者。离职禁用也不会强制关停已打开的离线 Agent；有此要求请加设备管理/每次任务授权。

## 4. 验收与上线边界

1. 登记员工登录成功；未登记或不属于本企业的账号必须拒绝。两名已登记员工应得到不同 workspace UUID、历史和文件目录。
2. 分配一份说明型 Skill，重新进入，在新会话中按名读取；撤销后再重新进入。使用唯一名称，避免与上游内置/个人同名 Skill 冲突。
3. 在 `files/` 放测试文本，要求实际模型读取并另存，核对磁盘；退出再打开核对会话与偏好。个人内容不写回公司分配表。
4. 离线回归：`python3 enterprise-workbench/runtime/verify.py`、`node --test enterprise-workbench/desktop/test/desktop.test.cjs` 以及服务端 README 的测试。跨端协议检查 `python3 enterprise-workbench/checks/desktop_api.py` 需要后端测试依赖和 Node：真实桌面控制器与 FastAPI 对话，只有钉钉上游及最后的 GUI 子进程用替身；不连接真实钉钉，不消耗模型额度。

已实现的基础版不等同生产认证：上线前需用**自己的企业应用、部署域名、真实员工与拒绝样本**走完一遍；落实 HTTPS、入口限流、数据库备份恢复、依赖审计、客户端签名和压测。首版未提供 Windows 安装包、多企业共库、集中聊天审计、管理员 Web 控制台和无条件实时撤权。上游许可证见根目录 `LICENSE`。
