# 08 · 后台账号开通、角色与撤会话

Status: 待补充信息
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**外部前置：**核对部署版现有后台账号的权威来源、角色字段及紧急恢复办法，只需结构和脱敏行为，不取密码/校验值。已存在账号服务时适配其数据，不开第二套账号库；仅当部署与本地单超管实现相符时，增加普通账号表。

**文件：**新增 `backend/app/ajazz_admin/{services/admin_accounts.py,repositories/admin_accounts.py,api/routes/admin_accounts.py,contracts/admin_accounts.py}`，修改 `api/routes/auth.py`、`api/dependencies.py`、`ajazz_workbench/main.py`、`tests/test_admin.py`（测试在 `backend/tests/`）。如需本地持久化，再新增 `ajazz_workbench/models/admin_account.py` 与独立 Alembic revision（与 01 协调单 head）；新设 `backend/tests/test_admin_accounts.py`。

**接口（拟新增）：**`GET/POST /api/admin/accounts`，`PATCH /api/admin/accounts/{id}` 启停，`POST /api/admin/accounts/{id}/reset-credential`；`auth/me` 可增补 `role`，保留原 CSRF 字段。服务端单独提供 `require_superadmin`，业务写入保留原 `Writer` 校验。超级管理员延续受控部署初始化/恢复，网页不创建第二位超级管理员。

- [x] 本地实现并验证独立管理扫码、授权绑定、浏览器一次性尝试和回调复核；已授权合成身份成功，普通员工、跨企业、扫码中途撤权和重放拒绝。不按显示名认领，不使用员工票据，不额外要求密码。
- [ ] 核对目标后台回调实际登记，真实扫码与 14 共同验收。
- [x] 先写 `test_disabled_admin_cookie_stays_revoked_after_reenable`：普通账号可查业务数据，但直调系统设置被拒；停用后旧 Cookie 不可读写，重新启用亦不能恢复旧会话；重置凭据同样撤销。
- [x] 红：`python -m pytest -q tests/test_admin_accounts.py`；覆盖恢复账号不可网页停用、跨企业请求、登录限流、CSRF、工作台凭据被拒。
- [x] 扩展现有管理员会话以绑定企业、独立 actor 和账号授权代次。每次后台请求核验当前状态和代次；管理 API 只返回允许公开的账号元数据。账号写入与撤权版本同一权威事务更新。不得写明文密码、校验值或重置材料到列表或日志，不迁移员工登录。
- [x] 本地后端门禁通过 `tests/test_admin_accounts.py`、`tests/test_admin.py`、`tests/test_admin_error_boundary.py`。
- [x] 本地审计：启用、停用、绑定、解绑各有固定动作名，记录操作者、目标、时间与结果，不记录凭据。见[组合版 HTTP 与审计检查](/private/tmp/ajazz-local-accept.4cgWRdSy/login/audit-combined-http.log)。
- [ ] 获准后验证目标账号来源和恢复路径；若已有账号，核对升级前后仍能以同一身份登录且权限不扩大。

- [x] 2026-12-14 隔离实现与验证。实现生产普通管理员账号的显式启用及禁用默认值。仅在单恢复超管、PostgreSQL 权威及同企业配置三项匹配时启用。隔离测试覆盖禁用、重置、角色校验、会话撤销与切换后恢复账号连续性。目标如有其他权威来源，仍需接入后才能启用。

## Comments

- 2026-12-13 验收核对。本地普通管理员账号、角色和旧 Cookie 撤销已实现并验证。见 `accounts/accounts-red.log`、`accounts/final-integrated-gate.log`、`browser-settings.log`。目标账号权威和恢复路径、后台回调实际登记及获准扫码仍待验。

- 2026-12-14 生产 API 的 `current_policy` 未启用普通管理员账号来源，管理侧钉钉回调地址为空。保留既有超管入口。先核实账号来源与恢复方案，再按授权启用及验证普通账号生命周期。管理回调登记与扫码验收见 14。
