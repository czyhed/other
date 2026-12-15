# AJAZZ 企业服务与管理后台

本目录保存 AJAZZ AI 工作台的**企业 FastAPI 后端、管理后台 Web、共享前端包、部署配置和历史发布材料**。当前员工 Windows 客户端在相邻的 [`../hermes/`](../hermes/) 开发，两者通过企业 API 对接。

更新日期：2026-12-04。本文按复制后的实际目录整理，描述本地源码归属；生产运行版本须另外结合容器镜像 ID、发布快照和验收回执判断。

## 1. 整个项目由哪些部分组成

```text
ajazz/
├── hermes/                              当前员工客户端开发工作树
│   ├── apps/desktop/                     原生桌面界面和 Electron 主进程
│   ├── enterprise-workbench/
│   │   ├── desktop/                      登录、员工会话和桌面接入
│   │   │   └── login/                    AJAZZ 本地登录窗
│   │   ├── runtime/                      员工工作区和受管网关
│   │   └── checks/                       企业接入验收
│   ├── hermes_cli/workbench/              企业模型与机器人 profile 接入
│   └── scripts/workbench/                Windows 便携包、瘦身及辅助验证
├── ajazz-ai-workbench/                    本目录：企业服务与管理后台
├── AGENT.md                              当前客户端版本与实测交接
├── 工程目录盘点.md                        两套工程的文件归属和旧源码索引
├── 清理清单.md                            保留、归档候选和待核实项
└── 复制记录-2026-12-04.md                 本次复制范围及核验结果
```


| 部分    | 技术与位置                                                                           | 责任                                                    |
| ----- | ------------------------------------------------------------------------------- | ----------------------------------------------------- |
| 员工客户端 | Electron、React、Hermes Python 运行时；[`../hermes/`](../hermes/)                     | 登录窗、聊天、机器人、文件工具、本机员工网关及 Windows 打包。                   |
| 企业后端  | FastAPI、SQLAlchemy、Alembic、PostgreSQL、Redis；[`backend/`](backend/)              | 钉钉核验、员工会话、人员名册、模型授权、调用准入和转发。                          |
| 管理后台  | React、TypeScript、Vite；[`frontend/admin-web/`](frontend/admin-web/)              | 独立管理员登录、人员和部门管理；其他管理模块仍有界面骨架。                         |
| 前端共享包 | [`frontend/packages/`](frontend/packages/)                                      | 管理端使用的 API client、类型契约和 UI 基础组件。                      |
| 服务端部署 | Docker Compose；[`deploy/server/`](deploy/server/)                               | 组装 FastAPI、PostgreSQL、Redis 和 Magpie 模型网关。供应商凭据留在服务端。 |
| 发布与追溯 | [`.scratch/v2-backend-release/`](.scratch/v2-backend-release/)、[`docs/`](docs/) | 保存发布候选、源码归档和历史验收依据。                                   |


当前目录没有 `frontend/workbench-web/`、`desktop/`、`local-agent/` 或 `openspec/`。旧员工前端、旧 Electron 过渡壳、Tauri 占位和旧 Harness Agent 保留在原位置，未复制到这里。员工端的新需求应从相邻 Hermes 工作树定位。

## 2. 本目录实际结构

```text
ajazz-ai-workbench/
├── backend/
│   ├── app/ajazz_workbench/               FastAPI Python 包
│   │   ├── main.py                       应用装配、资源生命周期与错误处理
│   │   ├── config.py                     配置模型与加载
│   │   ├── db.py                         异步数据库连接和会话
│   │   ├── cache.py                      Redis 客户端与依赖
│   │   ├── api/
│   │   │   ├── router.py                 /api/v1 启动与健康路由
│   │   │   └── routes/                   员工、管理员和推理 HTTP 接口
│   │   ├── contracts/                    Python 请求与响应数据契约
│   │   ├── models/                       SQLAlchemy 数据模型
│   │   ├── repositories/                 人员及企业身份数据访问
│   │   ├── middleware/                   请求标识与认证访问日志过滤
│   │   ├── dingtalk.py                   钉钉 OAuth 与企业通讯录核验
│   │   ├── auth_store.py                 登录票据、员工会话与推理凭据存储
│   │   ├── model_policy.py               员工可用模型目录与策略
│   │   ├── effective_gateway_policy.py   生效策略数据结构
│   │   ├── gateway_deployment.py         服务端策略加载与发布
│   │   ├── gateway_calls.py              逐次授权、脱敏、额度与调用准入
│   │   ├── hermes_chat.py                Hermes 消息校验、转换与转发
│   │   └── magpie_stream.py              上游 SSE 文本流解析
│   ├── migrations/                       Alembic 迁移环境与版本
│   ├── tests/                            后端行为与接口测试
│   ├── Dockerfile                        API 镜像构建
│   ├── alembic.ini                       数据库迁移配置
│   ├── pyproject.toml                    Python 工程及工具配置
│   ├── requirements.txt                  运行依赖
│   ├── requirements-dev.txt              测试与检查依赖
│   └── README.md                         后端专题说明与历史联调步骤
├── frontend/
│   ├── admin-web/
│   │   ├── src/                          管理后台页面、状态和接口适配
│   │   ├── tests/                        管理后台验收脚本
│   │   ├── index.html                    Web 页面入口
│   │   ├── package.json                  管理端依赖和命令
│   │   ├── tsconfig.json                 继承根 TypeScript 配置
│   │   └── vite.config.ts                React 构建及本地 API 代理
│   └── packages/
│       ├── api-client/                   共享 FastAPI 请求封装
│       ├── contracts/                    共享类型与契约样例
│       └── ui/                           共享组件、样式和视觉变量
├── deploy/
│   ├── docker-compose.yml                本地开发 API、PostgreSQL、Redis
│   ├── server/                           独立 Linux 服务端部署与配置检查
│   ├── acceptance/                       隔离流式调用链验收
│   └── macos/                            历史 macOS 客户端装配材料
├── docs/                                 阶段一、阶段二历史记录
├── .scratch/v2-backend-release/           后端发布候选及归档
├── third-party-licenses/                  第三方许可
├── .gitignore                            继承的忽略规则
├── CLAUDE.md                             继承的开发协作配置
├── AGENT.md                              继承的历史项目说明
├── package.json                          npm 工作区和命令，待整理旧入口
├── package-lock.json                     原 npm 锁文件，待与工作区同步整理
├── tsconfig.base.json                    共享 TypeScript 编译配置
├── COPY-MANIFEST.json                    复制时的 207 个来源文件及摘要
└── README.md                             当前工程入口，本文
```

树形图展示维护入口，未穷举每个测试、资源及初始化文件。旧工程逐文件表见[工程目录盘点](../工程目录盘点.md)。

### 后端接口文件

以下路径相对于 `backend/app/ajazz_workbench/api/routes/`。


| 文件                            | 职责与主要接口                                                                               |
| ----------------------------- | ------------------------------------------------------------------------------------- |
| `workbench_auth.py`           | `/api/workbench/auth/*`、`/api/workbench/me`、心跳、注销，以及工作台通道的调用与模型测试入口。                  |
| `dingtalk.py`（位于 Python 包根目录） | 生成钉钉授权地址、兑换上游授权、核验企业身份和通讯录员工信息。                                                       |
| `employee_inference.py`       | `POST /model/v1/session` 签发绑定员工会话的模型凭据；`POST /model/v1/chat/completions` 接收原生客户端推理请求。 |
| `admin_auth.py`               | `/api/admin/` 下独立的管理员认证、会话和写操作保护。                                                     |
| `admin_roster.py`             | 管理员的部门、员工名册与状态维护。                                                                     |
| `bootstrap.py`                | `/api/v1/bootstrap/*` 提供启动信息；不授予管理员权限。                                                |
| `health.py`                   | `/api/v1/health/live` 和 `/api/v1/health/ready`，分别检查存活与依赖就绪。公网代理可以只暴露部分路径。             |


`contracts/workbench_auth.py` 定义桌面授权、换码、心跳和员工资料数据；`contracts/model_policy.py` 定义模型目录与测试契约；`contracts/gateway_v1.py` 定义调用协议。持久名册模型在 `models/roster.py`，数据库访问在 `repositories/roster.py`。

### 管理后台核心文件

以下路径相对于 `frontend/admin-web/src/`。


| 文件                   | 职责                     |
| -------------------- | ---------------------- |
| `main.tsx`           | React 应用启动、共享 UI 样式载入。 |
| `App.tsx`            | 管理端主界面、模块切换及页面组织。      |
| `EmployeesPage.tsx`  | 人员名册页面与操作。             |
| `useAdminSession.ts` | 管理员会话状态和相关交互。          |
| `rosterApi.ts`       | 人员与部门管理接口适配。           |
| `styles.css`         | 管理后台布局与样式。             |
| `vite-env.d.ts`      | Vite 环境类型声明。           |


## 3. 客户端与服务端怎样连接

1. 员工在相邻 Hermes 客户端的 AJAZZ 登录窗点击登录，客户端在本机分配临时回环端口，并通过浏览器访问企业 `/api/workbench/auth/authorize`。
2. 企业服务把浏览器重定向到钉钉。授权后，钉钉先让浏览器回到企业 HTTPS 地址 `/api/workbench/auth/callback`；后端核验员工身份、名册和状态。
3. 浏览器按后端指示访问本次登录电脑的 `http://127.0.0.1:<临时端口>/callback`，把一次性授权结果交给客户端。该端口按次分配，未绑定某一台开发电脑。
4. 客户端请求 `/api/workbench/auth/exchange` 换取员工会话，读取 `/api/workbench/me`，再请求 `/model/v1/session` 获取模型授权。
5. 客户端准备员工工作区、启动受管本机网关并打开 Hermes 主窗；推理通过企业 `/model/v1/chat/completions` 通道处理。

员工接口、管理员接口和模型凭据各有权限边界。管理后台与员工端共享人员数据库，管理员 Cookie 与员工 Bearer 不能互相代用。模型供应商密钥由服务端管理，不下发到员工电脑。

客户端 RC5 的 Windows 认证请求按系统代理发送；登录后的 Python 模型请求有独立网络实现。当前测试版本、已验证的直连/代理范围与真实员工待验项见[客户端交接](../AGENT.md)。



&nbsp;

### 系统代理

![](orca-paste-1796356749443-e24e81b4-5a76-4219-87f3-c7aa75f66bbf.png)



### 模型调用链与 Magpie 网关

企业模型转发使用 **Magpie**。员工客户端先请求企业 FastAPI，由 FastAPI 校验员工身份、模型权限、部门策略和调用次数，再请求 Magpie；员工电脑使用企业签发的模型凭据，供应商密钥只由服务器上的 Magpie 持有。

```text
员工电脑                                      企业服务器
┌──────────────────────────┐                  ┌──────────────────────────────┐
│ Hermes 原生工作台        │                  │ FastAPI                       │
│   ↓                      │   企业 HTTPS     │ /model/v1/chat/completions   │
│ 本机员工网关             │ ───────────────→ │ 员工鉴权、授权、脱敏与准入  │
│ Agent、工具、机器人运行  │                  │   ↓ /v1/chat/completions     │
└──────────────────────────┘                  │ Magpie 模型网关             │
                                              │   ↓                         │
                                              │ 模型供应商                  │
                                              └──────────────────────────────┘
```


| 名称            | 运行位置                    | 职责                                         |
| ------------- | ----------------------- | ------------------------------------------ |
| Hermes 本机员工网关 | 员工电脑，源码在相邻 `../hermes/` | 运行 Agent、工具与机器人，管理本机 profile 和会话，使用企业模型通道。 |
| FastAPI 企业调用层 | 企业服务器，源码在本目录 `backend/` | 核验员工会话和模型凭据，处理模型权限、部门规则、脱敏和调用次数，再转发请求。     |
| Magpie 模型网关   | 企业服务器，独立容器              | 维护供应商连接、模型配置和供应商凭据，并向模型供应商发送请求。            |


本目录包含 **Magpie 的对接代码、部署模板和配置示例**；Magpie 自身的完整源码由独立项目维护，没有在本次复制中引入。

#### 从哪里查调用代码


| 文件                                                                                       | 职责                                                                                       |
| ---------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| [employee\_inference.py](backend/app/ajazz_workbench/api/routes/employee_inference.py)   | 客户端模型入口：`POST /model/v1/session` 签发模型凭据，`POST /model/v1/chat/completions` 核验请求并进入企业调用流程。 |
| [gateway\_calls.py](backend/app/ajazz_workbench/gateway_calls.py)                        | `admit_call()` 检查授权和有效策略，执行脱敏与调用次数预留。                                                    |
| [hermes\_chat.py](backend/app/ajazz_workbench/hermes_chat.py)                            | 校验、转换 Hermes 消息；`forward()` 向 Magpie 的 `/v1/chat/completions` 发出请求并处理返回。                 |
| [model\_policy.py](backend/app/ajazz_workbench/model_policy.py)                          | `magpie_client()` 配置 Magpie 地址和独立网关凭据，也承载员工模型目录与模型测试逻辑。                                  |
| [magpie\_stream.py](backend/app/ajazz_workbench/magpie_stream.py)                        | 解析上游 SSE 文本流和用量信息。                                                                       |
| [gateway\_deployment.py](backend/app/ajazz_workbench/gateway_deployment.py)              | 载入私有部署配置，发布员工模型授权及部门策略。                                                                  |
| [effective\_gateway\_policy.py](backend/app/ajazz_workbench/effective_gateway_policy.py) | 定义生效策略的数据结构。                                                                             |


#### 从哪里查部署和配置


| 文件或配置                                                                            | 用途                                                                               |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| [deploy/server/compose.yaml](deploy/server/compose.yaml)                         | `magpie` 服务使用 `MAGPIE_IMAGE` 指定的镜像，容器内监听 `41000`；模板不将该端口发布到宿主机，FastAPI 通过内部网络访问。 |
| `MAGPIE_IMAGE`                                                                   | 部署方提供包含 `@sha256:` 摘要的镜像引用，固定运行的 Magpie 镜像。                                      |
| [gateway-deployment.json.example](deploy/server/gateway-deployment.json.example) | FastAPI 私有部署配置的示例，包含企业策略、Magpie 地址及独立网关凭据文件路径。                                   |
| [magpie-providers.json.example](deploy/server/magpie-providers.json.example)     | Magpie 供应商连接配置示例；真实供应商地址、模型及密钥由部署方私下配置。                                          |
| [magpie-settings.json.example](deploy/server/magpie-settings.json.example)       | Magpie 运行设置示例。                                                                   |
| [deploy/server/README.md](deploy/server/README.md)                               | 私有配置的文件布局、策略发布和部署验收步骤。                                                           |


FastAPI 到 Magpie 使用独立网关凭据，Magpie 到供应商使用供应商凭据；两者与员工客户端的模型凭据分别管理。模型授权成功、请求通过准入、供应商返回完整回复是不同的验收步骤，应在发布记录中分别写明。

## 4. 开发和构建状态

### 本次复制完成的范围

本目录从 `$HOME/Downloads/hj/ajazz-ai-workbench/` 复制而来，原目录保留。复制时对 207 个来源文件逐个校验 SHA-256；没有复制旧员工客户端、Git 元数据、依赖环境、缓存和构建输出。来源摘要保存在 [COPY-MANIFEST.json](COPY-MANIFEST.json)，本次范围见[复制记录](../复制记录-2026-12-04.md)。

**此后修改的 README 等文件不再等于复制时摘要。** 清单用于追溯初始副本，不是持续更新的发布摘要。本目录尚无独立 Git 元数据；后续仓库管理需要另外安排。

### 后端开发

Python 依赖以 `backend/requirements.txt` 和 `backend/requirements-dev.txt` 为准。以下为准备新环境的参考命令，本次文档更新没有执行安装或启动：

```sh
# 在本目录执行；仅在尚无该环境时创建
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt

# 配好开发数据库和 Redis、按测试库需求完成迁移后启动
.venv/bin/uvicorn ajazz_workbench.main:app \
  --app-dir backend/app --host 127.0.0.1 --port 8000 \
  --lifespan on --no-access-log --reload
```

迁移、数据库配置及管理员初始化细节见[后端说明](backend/README.md)。其中的本机 HTTPS、测试企业和旧桌面环境变量属于历史联调场景，不能直接替代当前 Windows 交付配置。真实服务端配置与密钥应留在私有部署位置。

### 管理后台与待整理命令

管理端依赖 `frontend/packages/` 三个共享工作区，`tsconfig.json` 继承根 `tsconfig.base.json`。管理端脚本定义开发端口为 `5174`，Vite 将 `/api/admin/` 和管理启动信息代理到本机 `8000`。

根 `package.json` 和锁文件沿用原仓内容，当前状态如下：


| 命令或配置                                                                                                                                  | 状态                                                  |
| -------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| `dev:admin`、`build:admin`                                                                                                              | 目标包已复制；需先整理工作区、同步锁文件并安装依赖，再验证运行与构建。                 |
| `npm run build`                                                                                                                        | 仍串行调用旧 renderer、agent 和 desktop 构建，不能作为新目录的整工程构建入口。 |
| `review:desktop`、`dev:workbench-renderer`、`build:workbench-renderer`、`build:agent`、`build:desktop-transition`、`dev:desktop-transition` | 引用未复制的旧客户端，待移除或迁入历史说明。                              |
| `workspaces`、`package-lock.json`                                                                                                       | 仍包含旧 `desktop/*`、`local-agent/*` 等结构，需成对调整。         |


本次只更新 README，尚未修改这些命令、安装依赖或声明新目录构建通过。当前 Windows 客户端的构建入口应从 [`../hermes/enterprise-workbench/`](../hermes/enterprise-workbench/) 和 [`../hermes/scripts/workbench/`](../hermes/scripts/workbench/) 查找。

## 5. 部署文件怎样使用


| 位置                                                     | 用途与边界                                                                       |
| ------------------------------------------------------ | --------------------------------------------------------------------------- |
| `deploy/docker-compose.yml`                            | 本地开发，启动 API、PostgreSQL、Redis；带开发用端口映射和源码挂载，不作为生产模板直接使用。                     |
| `deploy/server/compose.yaml`                           | 独立生产部署模板，组合 API、PostgreSQL、Redis、Magpie；需要指定私有配置与已审核的镜像引用。与开发 Compose 分开使用。 |
| `deploy/server/check_config.py`                        | 检查部署配置与镜像等前置条件。                                                             |
| `deploy/server/*.example`                              | 配置示例；实际配置仍由部署方私下提供。                                                         |
| `deploy/acceptance/`                                   | 使用隔离数据与服务测试流式链路，不能据此宣称真实供应商与生产账号验收完成。                                       |
| `deploy/macos/`                                        | 旧 macOS 客户端装配材料，可能引用此次未复制的旧客户端目录；保留作历史参考。                                   |
| `.scratch/v2-backend-release/compatibility-candidate/` | 已冻结的后端发布候选，不作为默认日常编辑位置。与源码归档一同保存发布依据。                                       |


Compose 和 Dockerfile 依赖现有 `backend/`、`deploy/` 相对位置，搬迁时保持布局。生产部署步骤见[服务端说明](deploy/server/README.md)；该文档的历史部署状态应与当前[客户端交接](../AGENT.md)和实际镜像记录对照，不把模板存在视为已部署。

## 6. 文档与版本追溯


| 文档                                                                                                                   | 如何使用                           |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| [当前客户端交接](../AGENT.md)                                                                                               | 当前版本、故障修复、成品验收和下一项实测。          |
| [工程目录盘点](../工程目录盘点.md)、[清理清单](../清理清单.md)                                                                            | 两套工程的归属与归档候选；清单不表示文件已经删除或移动。   |
| [本目录 AGENT.md](AGENT.md)                                                                                             | 从原工程复制的历史说明，旧目录引用可能尚未修订。       |
| [阶段一验收](docs/phase-1-acceptance.md)、[阶段二集成](docs/phase-2-integration.md)、[阶段二源码运行记录](docs/phase-2-source-runtime.md) | 保留当时的日期、源码边界及结果，不当作新目录的最新验证结论。 |
| [后端说明](backend/README.md)、[部署说明](deploy/server/README.md)                                                            | 专题实现与操作细节；历史环境和路径应按本轮实际目标核对。   |


发布记录应绑定：源码工作树快照摘要、客户端 ZIP 摘要、后端容器镜像 ID、测试环境、实测结果、待验项和回退位置。当前源码副本、冻结候选和线上运行镜像分别登记。

本次 README 更新仅核对目录、关键源码与现有脚本，未运行应用测试、前端构建或服务器部署。继承的 `CLAUDE.md` 引用的 `docs/agents/` 在本地副本中缺失，后续需补齐或修订其指引。