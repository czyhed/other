# AJAZZ 后端架构导览

**先看 [应用入口](app/ajazz_workbench/main.py)，再按业务找路由。** 本目录是一套共享 FastAPI 后端：同时服务 AJAZZ 管理后台和员工工作台。管理端和员工端分别在 `ajazz_admin` 和 `ajazz_workbench` 包内维护。

## 1. 后端依赖什么

| 依赖 | 当前职责 |
| --- | --- |
| **FastAPI／Python 3.12+** | 注册 HTTP 路由、注入请求依赖，处理校验和异常。应用入口是 `ajazz_workbench.main:app`。 |
| **PostgreSQL／异步 SQLAlchemy／Alembic** | 保存员工、部门、企业身份、企业 Skill、调用报表及本地普通管理员授权代次；数据库变更由迁移管理。 |
| **Redis** | 保存登录票据、管理员和员工会话，以及网关生效策略、额度和调用账本。这里不只是可随意清空的缓存。 |
| **钉钉** | 核验员工企业身份。员工登录和管理员登录使用独立凭据。 |
| **Magpie** | 私网模型网关，提供模型目录和上游推理。AJAZZ 自己校验员工身份、模型授权和请求准入，不把这些决策交给 Magpie。 |

FastAPI 的启动生命周期创建 PostgreSQL 与 Redis 连接；[db.py](app/ajazz_workbench/db.py) 为请求提供异步数据库会话，[cache.py](app/ajazz_workbench/cache.py) 提供 Redis。`api/router.py` 只汇总 `/api/v1` 的健康检查和初始化接口；`/api/admin`、`/api/workbench` 和 `/model/v1` 等其余入口由 `main.py` 注册。

## 2. 当前目录怎么读

| 要维护的业务 | HTTP 入口与应用服务 | 持久化与共享规则 |
| --- | --- | --- |
| 管理员登录、CSRF、退出 | [登录路由](app/ajazz_admin/api/routes/auth.py)与[管理会话依赖](app/ajazz_admin/api/dependencies.py) | Redis 保存 Cookie 对应会话；`auth/me` 返回服务端核验的 `admin`／`superadmin` 及 CSRF Token。普通账号每次请求复核 PostgreSQL 的启用状态和授权代次。 |
| 本地后台账号管理 | [账号路由](app/ajazz_admin/api/routes/admin_accounts.py)调用[账号服务](app/ajazz_admin/services/admin_accounts.py) | [账号仓储](app/ajazz_admin/repositories/admin_accounts.py)按企业锁定[独立账号](app/ajazz_workbench/models/admin_account.py)，启停、重置和绑定变更原子增加代次。仅超级管理员可维护；配置恢复账号不在网页可写集合。默认关闭，`ADMIN_LOCAL_ACCOUNTS_ENABLED` 仅在 local／development／test 生效；生产权威来源未核实，不能作为第二套生产账号库启用。 |
| 管理员钉钉扫码 | [独立扫码路由](app/ajazz_admin/api/routes/dingtalk_auth.py)调用[扫码服务](app/ajazz_admin/services/dingtalk_login.py)与[提供方适配](app/ajazz_admin/adapters/dingtalk_admin.py) | [Redis 尝试仓储](app/ajazz_admin/repositories/dingtalk_attempts.py)保存 120 秒、浏览器绑定且一次性消费的状态。回调复查企业稳定身份、启用和授权代次；取消、新尝试、密码登录及退出阻止旧回调签发会话。独立管理应用及精确回调缺失时明确不可用，不继承员工 OAuth 配置。 |
| 名册、调部门、启停 | [管理路由](app/ajazz_admin/api/routes/roster.py)调用[名册服务](app/ajazz_admin/services/roster.py) | [管理仓储](app/ajazz_admin/repositories/roster.py)按企业读取和锁定员工；预登记与员工扫码共用[身份建档](app/ajazz_workbench/repositories/roster.py)。 |
| 管理模型授权 | [授权路由](app/ajazz_admin/api/routes/models.py)调用[授权服务](app/ajazz_admin/services/model_access.py) | [管理仓储](app/ajazz_admin/repositories/model_access.py)按修订写入授权；[共享读取逻辑](app/ajazz_workbench/repositories/model_access.py)提供准入和预览所用的策略快照。 |
| 用量汇总和调用记录 | [报表路由](app/ajazz_admin/api/routes/usage.py)、[时间窗口与覆盖率](app/ajazz_admin/services/usage.py) | [报表仓储](app/ajazz_admin/repositories/usage.py)查询 PostgreSQL；[投影进程](app/ajazz_workbench/usage_projection.py)消费事件并更新同一份数据。 |
| 企业 Skill | [管理路由](app/ajazz_admin/api/routes/company_skills.py)发布和撤回；[员工路由](app/ajazz_workbench/api/routes/company_skills.py)按部门列出与下载 | 两端共用[发布记录](app/ajazz_workbench/models/company_skill.py)和[响应类型](app/ajazz_workbench/contracts/company_skills.py)。 |
| 员工扫码、建档、换票与公开网页工具 | [工作台路由](app/ajazz_workbench/api/routes/workbench_auth.py) | [钉钉身份核验](app/ajazz_workbench/dingtalk.py)、[登录票据](app/ajazz_workbench/auth_store.py)、[网页访问](app/ajazz_workbench/public_web.py)。 |

`ajazz_workbench.main` 把两端接入同一个 FastAPI 生命周期。`ajazz_admin` 的服务直接引用共享配置、ORM 及领域规则。员工路由、模型准入和投影进程可独立引用 `ajazz_workbench` 的模块。SQLAlchemy 模型在 `ajazz_workbench/models/`，Alembic 迁移在 `migrations/versions/`。

### 阅读一条员工推理请求

1. `employee_inference.py` 从模型凭据及其父会话查员工，并向名册复核身份和状态。
2. `gateway_calls.py::admit_call` 检查当前模型授权及部门规则；Redis 原子操作核对生效规则、预留额度，并记录员工、部门、模型及调用 ID。
3. `hermes_chat.py::forward` 将原生推理请求转给 Magpie，`magpie_stream.py` 解析 `gateway.v1` 流。用量事件进入 Redis Stream 后，由投影进程写入 PostgreSQL。管理报表只汇总有可信回执的 Token 数，并返回数据覆盖情况。

## 3. 管理后台分层

`ajazz_admin/api/routes/` 处理 HTTP 参数、认证依赖、错误和响应映射。`contracts/` 定义管理端使用的请求与响应。`services/` 承担业务校验与事务边界，`repositories/` 执行带企业范围的数据访问。共享的员工会话、模型策略、发布记录与调用事件类型由 `ajazz_workbench` 维护。

### 这是领域驱动设计（DDD）吗？

**这是分层架构，不等于 DDD。** 四层回答「代码放在哪里」；DDD 更关心「业务概念怎么命名、规则和边界怎么表达」。本项目适合先借用 DDD 的做法：用[术语表](../../../GLOSSARY.md)区分「模型授权」「模型监控」「上游渠道」，把「部门是个人模型授权上限」「员工调岗不改历史调用归属」放到各自明确、有测试的业务操作中。`models/` 里的 ORM 是数据库模型，不能仅因为有个 `Model` 层就把它称为领域模型。

当前不建议为了叫 DDD 就新增一整套 `domain/`、聚合根或事件总线。先让重要规则有一个明确归属、一个可测试的入口，再按实际复杂度决定是否独立出领域模块。

## 4. 改动时去哪里验证

| 改动 | 就近测试 |
| --- | --- |
| 管理后台登录、越权、CSRF 和账号撤权 | [test_admin.py](tests/test_admin.py)、[test_admin_accounts.py](tests/test_admin_accounts.py)、[test_admin_error_boundary.py](tests/test_admin_error_boundary.py)；两种角色的模型授权→员工调用→用量查询见 [test_admin_mvp_integration.py](tests/test_admin_mvp_integration.py) |
| 管理员扫码的授权、取消、过期和重放 | [test_admin_dingtalk.py](tests/test_admin_dingtalk.py)，通过 HTTP 边界与测试提供方核验；不替代已登记管理应用的本人真实扫码验收 |
| 钉钉回调、员工名册与换票 | [test_workbench_auth.py](tests/test_workbench_auth.py)、[test_roster.py](tests/test_roster.py)、[test_auth_local_services.py](tests/test_auth_local_services.py) |
| 员工推理、网关准入或用量 | [test_employee_inference.py](tests/test_employee_inference.py)、[test_gateway_calls.py](tests/test_gateway_calls.py)、[test_gateway_stream.py](tests/test_gateway_stream.py) |
| 企业 Skill 发布与撤回 | [test_company_skill_routes.py](tests/test_company_skill_routes.py) |

分层时保持现有 HTTP 契约、管理与员工鉴权隔离、扫码建档先提交再签票、以及网关的原子准入。实际启动、隔离测试配置与服务器发布分别见 [后端 README](README.md) 和 [部署手册](../deploy/server/README.md)。目录结构和代码阅读结果不代表线上部署已同步。
