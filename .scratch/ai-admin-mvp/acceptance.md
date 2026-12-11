# 09 · 管理后台 API 本地验收记录（部分）

**结论：下表本地流程已有证据；09 未完成。** 使用同一隔离测试企业、真实 FastAPI、PostgreSQL 与 Redis。模型回包来自本地合成网关；不作为部署版 Magpie 的监控或渠道证据。

| 菜单 | API | 正向结果 | 拒绝／不可用结果 | 证据 |
| --- | --- | --- | --- | --- |
| 平台概览 → 用量／调用日志 | `GET /api/admin/usage`、`GET /api/admin/calls` | 真实原生 SSE 和 `gateway.v1` 调用进入用量投影后可查询；个人 1,000 Token，调部门前后分别计 800／200 | 重复网关调用返回 409，不重复计入；缺可信回执不记作零 | [汇总与重试](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/report-fixture.log)、[无回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/model-http.log) |
| 权限管理 | `GET /api/admin/departments`、`GET/POST /api/admin/employees`、`PATCH /api/admin/employees/{id}` | 预登记、重复请求、调部门和启停可回读 | 未登录／员工凭据 401，缺 CSRF 403；停用员工请求被拒，恢复不使旧会话复活 | [登录与名册](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/admin-and-skill-http.log) |
| 模型管理 | `GET /api/admin/models`、部门和员工 `GET/PUT …/model-access` | 管理写入回读、刷新员工票后真实推理、恢复继承 | 过期修订返回 409；撤部门上限拒绝旧票；显式空名单不能再次发票 | [模型授权](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/model-http.log) |
| 网关治理、平台运行概况 | `GET /api/admin/gateway/channels`、`GET /api/admin/overview` | 12 月 11 日，真实本地 Magpie 专用实例的 4 个窗口逐桶核对通过，包含调用、输入／输出 Token、已计价费用（USD）、未计价调用数及两个公开模型的聚合。网关固定渠道和公开模型映射来自配置 | 无管理会话返回 401；未证实实例范围、缺少映射或上游失效时显示不可用。目标服务器仍未核验 | [本地真实 API 比对](/private/tmp/ajazz-admin-mvp.HSCwsq86/magpie-viz/https-dashboard-compare.log) |
| Skill 管理 | `GET/POST /api/admin/skills`、`POST /api/admin/skills/{id}/withdraw` | 本机签名发布，目标部门可见并下载；撤回回读 | 重复版本 409，非目标部门和撤回后的旧地址均拒绝下载 | [签名发布／撤回](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/admin-and-skill-http.log) |
| 系统设置 | `GET /api/admin/auth/me` | 已验证会话返回 `superadmin` 和 CSRF Token，实际浏览器显示六个一级菜单 | 退出后会话检查返回 401。普通管理员账号、管理侧钉钉扫码和部署恢复仍待核验 | [本机 HTTPS 浏览器回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/magpie-viz/browser-admin-session-check.log)、[外部前置](/private/tmp/ajazz-admin-mvp.HSCwsq86/EXTERNAL-PREREQUISITES.md) |

## 新增自动化回归

`backend/tests/test_admin_mvp_integration.py::test_admin_to_employee_call_to_usage` 复用现有测试夹具，从管理 API 写入员工授权，刷新已核验的合成员工票据，调用回环合成网关，再经 Redis 与 PostgreSQL 投影。经管理 API 核对：一条成功调用，5 个输入 Token、3 个输出 Token，合计 8 个 Token。旧票替换与丢弃回执两项临时变更均让测试按预期失败。见[失败证据](/private/tmp/ajazz-09-evidence.73vpiyHs/red.log)和[完整后端门禁](/private/tmp/ajazz-09-evidence.73vpiyHs/gate-03.log)。

`test_roster_disable_revokes_existing_model_session` 通过管理 API 停用和恢复同一名合成员工。停用期间推理返回 403，恢复后旧模型凭据返回 401，两次均未向上游发起请求。重新完成合成身份核验并取得新模型凭据后，仅向合成网关发起一次成功调用。[跨模块验收结果](/private/tmp/ajazz-admin-mvp.HSCwsq86/magpie-viz/backend-admin-roster-integration.log)

回执只列合成操作结果，不含员工标识、正文、附件、凭据或实际扫码材料。没有变更生产或业务数据库。完整结论取决于 05／08。
