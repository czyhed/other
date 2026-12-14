# 09 · 管理后台 API 本地验收记录（部分）

## 2026-12-13 · 新本机验收环境

[本机验收入口](本机验收入口.md) 与 19443 的历史预览独立。首个隔离候选使用真实 HTTPS FastAPI、PostgreSQL、Redis、专用 Magpie 和不对外转发的合成模型。账号、签名、费用均为本地测试配置。

- [实际业务接口](/private/tmp/ajazz-local-accept.4cgWRdSy/baseline.log)：真实 SSE／非流式合成调用经投影进入明细和个人／部门汇总，核对 1,000 个已确认 Token，另验证 Skill 验签、目标部门下载及撤回。
- [模型组与调用账本](/private/tmp/ajazz-local-accept.4cgWRdSy/groups-ledger.log)：首次核验后选默认 A，人工改 B 后再次模拟登录不覆盖；旧票与显式空名单被拒。5 条记录对应 3 次实际派发、2 次未派发拒绝。
- [权限隔离](/private/tmp/ajazz-local-accept.4cgWRdSy/rolecheck.log) 与 [专用 Magpie 三个窗口](/private/tmp/ajazz-local-accept.4cgWRdSy/monitor-retest.log)：普通管理员账号管理 403；员工票与管理 Cookie 不互通；真实回环指标与管理接口的时间桶、Token、USD、计价覆盖和公开模型一致。

上述联调证据对应首个本地候选。现已切换到 `ebd9d2ea`，从提交重新构建并核对现场 HTML；Alembic 升级／降级／再升级、Ruff 及 [614 项后端测试](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/pytest.log) 通过。该版本的 [推理与计费汇总](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/baseline.log) 和 [部署隔离的本机 Magpie 三窗口比对](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/monitor.log) 已实际重跑。目标服务器 Magpie、管理员账号权威和真实扫码证据仍缺，09 保持部分验收。

当前本机已更新到 `bfa26500`。从固定提交重新构建并核对 HTTPS HTML；[后端 629 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/pytest.log) 与 [本机监控三窗口](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/monitor.log) 再次通过。重新核验、按文本能力计算可用模型与截断用量结果另有[合并候选专项](/private/tmp/ajazz-local-accept.4cgWRdSy/models/last-merged-critical.log)，属于隔离测试，而非目标环境观察。

测试提交 `a1ac241d` 仅补两项后端回归：旧票所剩最后一个模型失去文本能力后拒绝且不派发；授权记录丢失后重新核验不会重放已完成分组。[631 项后端门禁](/private/tmp/ajazz-local-accept.4cgWRdSy/models/followup-backend-full.log)通过。运行源码无差异，继续部署 `bfa26500`，既有实际浏览器证据有效。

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
