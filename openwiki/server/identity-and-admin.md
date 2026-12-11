---
type: architecture
title: 企业身份、会话与管理后台
description: 解释 FastAPI 资源生命周期、钉钉与名册核验、Redis 一次性票据和滚动会话、数据库撤权版本，以及独立管理员 Cookie 与 CSRF 边界。
tags: [authentication, authorization, admin, persistence]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T06:02:18.387Z
sources:
  - id: openwiki-source-b9ff1ed38813f5f430ddffb7
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/admin_auth.py
  - id: openwiki-source-546abb6928d8da3fc7b90fff
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/admin_roster.py
  - id: openwiki-source-42b70324d22c59aba4fbb219
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/health.py
  - id: openwiki-source-3d259deaa7255ed9d1a4cac2
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/workbench_auth.py
  - id: openwiki-source-4e36cde6cf9be2ed08305821
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/auth_store.py
  - id: openwiki-source-be50afdb749ee4cf582d108c
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/dingtalk.py
  - id: openwiki-source-71d49661514788e7e4d2b55a
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/main.py
  - id: openwiki-source-44033f23f8fa634a1876600a
    resource: repo://ajazz/ajazz-ai-workbench/backend/migrations/versions/0004_employee_auth_generation.py
  - id: openwiki-source-337c638d76ebe1b4ff830784
    resource: repo://ajazz/ajazz-ai-workbench/frontend/admin-web/src/App.tsx
  - id: openwiki-source-bf081a25943b9d69b64897c8
    resource: repo://ajazz/ajazz-ai-workbench/frontend/admin-web/src/rosterApi.ts
  - id: openwiki-source-eef21ded407b85afba35657d
    resource: repo://ajazz/ajazz-ai-workbench/frontend/admin-web/src/useAdminSession.ts
  - id: openwiki-source-cec7cb59728b9a3cf75d4c36
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/auth.cjs
  - id: openwiki-source-99a57b17c7ea1846e5b7d275
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/workbench.cjs
generated: { by: "claude-code", at: "2026-12-07T06:02:18.387Z" }
---

# 企业身份、会话与管理后台

本页路径相对于 `ajazz/ajazz-ai-workbench/`。桌面发起流程见[员工运行时](../client/employee-runtime.md)，模型凭据的使用见[模型调用](model-gateway.md)。

## 应用装配与状态所有权

`backend/app/ajazz_workbench/main.py` 创建 FastAPI `api`，注册员工登录、模型推理、管理员、名册及公司技能路由；导出的 `app` 是外层 CORS 包装。`lifespan()` 用退出栈管理数据库引擎与 Redis 客户端，向请求提供异步数据库会话工厂，退出时释放两类资源。

持久名册由 PostgreSQL／SQLAlchemy 管理，短期认证状态由 Redis `TicketStore` 管理。两者不能互相替代：票据存在后仍须重新查名册。`GET /api/v1/health/live` 只返回存活；`ready` 在 3 秒整体期限内执行数据库 `SELECT 1` 和 Redis `PING`，失败返回脱敏 503，不检查钉钉与供应商健康。

## 钉钉登录如何落到企业名册

`dingtalk.py::employee_identity` 兑换用户授权，核对 corpId，再取 unionId，并使用企业应用权限查询通讯录。通讯录检查排除外部联系人、未激活账号和身份不匹配；员工名称来自企业通讯录。

回环登录的服务端流程：

1. `GET /api/workbench/auth/authorize` 校验回环端口、state、S256 challenge，预留 state 并创建带浏览器 Cookie 摘要的 flow，重定向钉钉。
2. `GET /api/workbench/auth/callback` 核对原浏览器 Cookie 并一次性消费 flow，再核实企业身份及名册状态。
3. 先提交名册数据库事务，再签发绑定桌面 state、redirect 与 challenge 的短期 grant；不为可能回滚的员工记录发凭据。
4. `POST /api/workbench/auth/exchange` 检查 JSON、重复字段、4 KiB 上限及 PKCE 绑定。正确绑定后以 Redis `GETDEL` 竞争一次性 grant，只有赢家可以换取会话。
5. 签发前再次核对员工、核验状态、在职状态及撤权版本。`/me` 返回员工 UUID 作为 `workspace_id`，避免桌面自己选择身份。

生产分支有额外限制：`APP_ENV=production` 下未知员工不能自行注册，须先已有名册项；管理员预登记只创建待核验绑定，必须经过员工真实钉钉授权才可提升为已核验。非生产 `ensure_employee` 可以创建经提供方核验的新档案，不应把这条开发行为当作生产开放注册。

后端还提供 `/auth/desktop/start`、`/auth/desktop/open`、`/auth/desktop/result` 的请求票据与轮询交付路径：未完成时返回 202，完成后核对 verifier 并消费结果。当前已检查的 Hermes `auth.cjs::browserCode` 使用上述回环 authorize/exchange 路径；这些新增服务端接口的存在不能证明当前正式员工包已切换。

## 会话、模型凭据与撤权

`TicketStore` 按企业及 handle 的摘要组成 Redis key，票据内容不可变。员工会话空闲期为 **1800 秒**，模型凭据记录父会话 key、模型映射与策略版本。

| 事件 | 具体语义 |
| --- | --- |
| 普通员工 API 请求 | `current_employee` 先查身份及名册，再续父会话 |
| `POST /auth/heartbeat` 传 null | 仅续桌面员工会话 |
| 心跳携带模型凭据 | Lua 先检查父子存在且绑定一致，再同时续两个 TTL；失败不延长任意一个 |
| 签发模型凭据 | 原子确认父会话存在、创建子凭据并续父会话 |
| 注销 | 删除所呈现的父会话，模型入口随后的父会话核对使其子凭据失效 |
| 停用／挂起或已核验身份撤回 | PostgreSQL 触发器在同一事务中推进员工 `auth_generation`，旧票据／会话后续验证失败 |
| 重新启用／重新绑定 | 不恢复旧撤权版本，需重新扫码获取新凭据 |

`verified_subject` 每次校验身份仍绑定原员工、`verified_at` 有效、状态 active、generation 一致。缺少／失效身份或版本不匹配为 401，已停用状态为 403。撤权依赖这些在线检查，不是对员工机器已下载数据的远程擦除。

## 管理员与员工权限相互独立

`api/routes/admin_auth.py` 使用部署者配置的独立超级管理员，要求管理员企业与钉钉企业一致、合法 HTTPS Origin 和有效密码校验值；不完整时返回 `admin_not_configured` 503。没有员工 Bearer 升级管理员的流程。

管理员登录核对 Origin 并使用 Redis 限流，成功设置 Secure、HttpOnly、SameSite=Strict Cookie，返回独立 CSRF token。Cookie 只用于定位 Redis 会话，服务端 key 还绑定管理员配置摘要；更改企业、Origin、用户名或密码校验值会让旧 Cookie 无法定位原会话。

写操作使用 `Writer`：要求 Origin 精确匹配，且只有一个正确 `X-CSRF-Token`。注销也走此约束，删除 Redis 会话并清 Cookie。员工 Bearer、管理员 Cookie、模型推理凭据分别用于各自入口。

名册接口提供部门列表、分页员工、预登记和按企业锁定的员工更新。管理员预登记 `verified=False`，修改部门／状态提交数据库事务，不代替员工本人核验。

## 管理 Web 的真实接入范围

`frontend/admin-web/src/rosterApi.ts` 只向同源 `/api/admin/` 发请求，使用同源 Cookie、不缓存、禁止重定向；写操作附 CSRF。`useAdminSession.ts` 区分未登录、禁止、未配置、暂不可用及已验证状态；注销失败会重新核验，而不是声称服务端已退出。

`App.tsx` 的员工名册页接入这套会话和 API；总览、网关治理、费用及审计仍包含硬编码合成数据、演示状态或预留按钮。bootstrap 连通或界面上的“在线”“数据已确认”文字不能用作生产治理／计费证据。

## 错误与测试边界

员工路由有自己的 `AuthRoute`：认证失败返回简洁错误码，数据库／Redis 错误转换为 503，响应带 no-store、no-referrer 等头；不会回显上游或存储异常。全局异常处理另返回带 request ID 的错误对象。因此调用方须按具体 API 契约解析，不能假定所有入口返回相同错误 JSON。

重点测试：`test_workbench_auth.py` 覆盖浏览器绑定、坏 PKCE 不消耗票据、并发兑换、名册复核与上游错误脱敏；`test_employee_inference.py` 覆盖父子凭据与撤权后重新启用；`test_auth_boundary.py`／`test_admin.py` 核对管理员边界。数据库触发器迁移必须实际执行，只有 ORM 字段不足以完成撤权语义。

本轮未运行完整后端套件或真实扫码；准备方法见[运行与测试](../operations/run-and-test.md)。公司技能写权限复用此管理员体系，详见[技能与工具](company-capabilities.md)。
