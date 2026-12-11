---
type: integration
title: 公司技能与企业工具边界
description: 说明维护源码中的公司 Skill 包发布、签名、部门下载授权与撤回，以及公开网页工具的边界，区分后续候选能力。
tags: [skills, tools, distribution, authorization]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T06:02:18.387Z
sources:
  - id: openwiki-source-00ddd793f053882a1dfe7595
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/company_skills.py
  - id: openwiki-source-3d259deaa7255ed9d1a4cac2
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/workbench_auth.py
  - id: openwiki-source-aef00db030b9a4c73a68f4de
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/company_skills.py
  - id: openwiki-source-adaa99ae4cd01fb58087a6a7
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/config.py
  - id: openwiki-source-aab0296c432c860506ee761a
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/contracts/company_skills.py
  - id: openwiki-source-3fec1053acfdee8cfe5a63c9
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/models/company_skill.py
  - id: openwiki-source-bee202cbac45f5ed25f98278
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/models/roster.py
  - id: openwiki-source-f6582ea2879d27134860a857
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/public_web.py
  - id: openwiki-source-c2838d21e8603a2cb3485904
    resource: repo://ajazz/ajazz-ai-workbench/backend/migrations/versions/0005_merge_auth_and_skills.py
  - id: openwiki-source-1e5e6cee5fc887522800840d
    resource: repo://ajazz/ajazz-ai-workbench/backend/tests/test_company_skill_routes.py
  - id: openwiki-source-32ee5aa147457643ffc397fe
    resource: repo://ajazz/ajazz-ai-workbench/backend/tests/test_public_web.py
  - id: openwiki-source-6d754a05497f1c72689ba461
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/windows.cjs
  - id: openwiki-source-2391177a711a51af2b639691
    resource: repo://development/employee-tool-capabilities/spec.md
  - id: openwiki-source-752ec60adf7a08d7b76c64a9
    resource: repo://handoff/2026-12-05-workspace-changes.md
generated: { by: "claude-code", at: "2026-12-07T06:02:18.387Z" }
---

# 公司技能与企业工具边界

本页企业源码相对于 `ajazz/ajazz-ai-workbench/backend/`。管理员认证与员工名册依赖见[身份与管理](identity-and-admin.md)；客户端启动时的说明型技能与网关见[员工运行时](../client/employee-runtime.md)。

## 当前公司 Skill 的责任与数据

`company_skills.py` 负责检查原生 ZIP 和生成规范签名负载；`api/routes/company_skills.py` 管理发布、目录和下载。`CompanySkillRelease` 将包字节、摘要、大小、企业、部门列表、版本、签名及发布状态保存在数据库。版本唯一键是 `(enterprise_id, skill_name, version)`，状态为 `published` 或 `withdrawn`。

| HTTP 入口 | 权限与行为 |
| --- | --- |
| `GET /api/admin/skills` | 独立管理员会话；列出本企业版本元数据 |
| `POST /api/admin/skills` | 管理员写权限；检查部门归属、包内容、签名后提交 |
| `POST /api/admin/skills/{id}/withdraw` | 管理员写权限；锁定本企业版本并改为 withdrawn |
| `GET /api/workbench/skills` | 当前在职员工；按当前企业与部门筛选已发布项 |
| `GET /api/workbench/skills/{id}/download` | 再次按当前企业／部门授权；核对包摘要后返回 ZIP |

目录读取显式延迟加载包正文；下载只读取请求的获准版本。调岗或撤回后的下一次目录／下载请求会重算结果；无权限或不可见版本返回 404。下载响应包含 `X-Content-SHA256` 和 `Cache-Control: no-store`。这不意味着服务器会删除已下载的员工本地文件。

## 从包到版本的关键流程

```text
管理员提交 version + department_ids + package_base64
  → Writer 校验管理员 Origin 与 CSRF
  → 核对所有部门属于当前企业
  → base64 解码并 inspect_package()
  → 从根 SKILL.md 解析 name/description
  → 计算 ZIP SHA-256、构造不可变版本元数据
  → 独立 Ed25519 私钥签署规范 JSON
  → 数据库提交
  → 员工按当前部门读取目录，再按需下载
```

包压缩体最多 4 MiB、展开总量最多 16 MiB、最多 256 个条目。校验拒绝路径穿越、Windows 别名路径、大小写重复项、加密包及链接／设备条目，要求根 `SKILL.md` 有有效 YAML 元数据，并读取所有资源校验解压与 CRC。该检查验证包结构与完整性，不是对技能内容或可执行资源的语义审核。

签名密钥配置为独立的 `AJAZZ_COMPANY_SKILL_SIGNING_KEY`；缺失或无效时发布返回 503，不借用模型网关密钥。签名负载包含排序后的部门列表、企业、版本 UUID、包摘要、字节数、技能名和版本，使用排序键的紧凑 ASCII JSON。返回元数据包括公钥和 key ID；客户端信任根的配置与完整发布产品验收仍需独立核对。

重复发布相同企业／技能／版本返回 409，即使此前已撤回也不能原位替换。更新应发布新版本。路由测试还验证数据库拒绝重写已发布版本的不可变字段。

## 已有实现与后续候选

当前 `PublishSkill` 要求 1 至 200 个部门 UUID，没有全员 audience 字段；员工模型有单个 `department_id`，现有筛选基于这个部门。维护迁移包含 `0003_company_skills`，并在 `0005_merge_auth_and_skills` 合流。不能把规格中的兼属多部门、全员覆盖、发布覆盖预览和完整发布审计当作已落入当前维护源码。

2026-12-05 交接记录将 `0006_company_skill_audience` 列在隔离候选与补丁中，记有 347 项测试回执，并明确未见生产发布回执。`development/employee-tool-capabilities/spec.md` 进一步规定 Tool／Skill／MCP 管理目录、组件下载、员工 OAuth、浏览器和桌面控制及多媒体验收；这些是目标规格，具体是否集成须沿当前调用代码和发布产物另核对。

启动档案携带 `name/content` 的说明型技能，由 Hermes `windows.cjs` 写入 `company-skills/<内容摘要>/`；它与这里的签名 ZIP 目录是不同接口。本轮没有确认两者已经在一个正式员工包中形成完整自动安装／撤回链。

## 员工公开网页工具

`POST /api/workbench/tools/web` 使用当前在职员工 Bearer，只接受 JSON、禁止查询串，限制请求体 32 KiB，并校验 `web_search`／`web_extract` 契约。接口只把任务参数交给 `public_web.py`，返回不可信搜索结果或摘录候选，不会自动提交给模型。客户端断开会取消活动抓取任务。

- 搜索需要显式配置的 SearXNG 服务；没有默认供应商或默认密钥。提取公开页面不要求先配置搜索。
- URL 只接受无凭据的 HTTPS 443；拒绝内网地址、认证路径和敏感查询参数；DNS 返回的所有地址均须为公网。
- 网络连接固定到已验证 IP，同时使用原主机名做 TLS 校验，避免验证后重新解析；每次跳转重新验证，最多 3 次。
- 一次操作共享 10 秒期限，响应最多 1 MiB；只提取 HTML／纯文本等支持内容，拒绝认证墙和不支持的压缩响应。
- 提取最多 5 个 URL，单项字符上限最多 20,000；批量结果保留各项状态，失败不会伪造为空的成功结果。

这条 HTTP 提取路径不继承员工浏览器 Cookie、登录状态或本机代理；也不授予浏览器控制或模型权限。摘录进入模型前的用户确认属于调用方责任，不能把后端模块注释视为已证明客户端实现了确认流程。

## 测试与待验证事项

`test_company_skill_routes.py` 覆盖部门变更、只读取指定包、Origin／CSRF 撤回、签名验证、版本重复及数据库不可变约束。`test_public_web.py` 覆盖 DNS、重定向、限时、内容上限和认证墙；`test_employee_web_route.py` 覆盖员工鉴权、参数、请求体上限及断线取消。

本轮未运行这些后端套件，也未下载、解压或执行候选组件。真实管理员发布 → 员工客户端安装 → 主会话和机器人实际调用 → 撤回后的停止行为，仍需目标环境联合验收。准备与测试命令见[运行与测试](../operations/run-and-test.md)。
