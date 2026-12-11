# 08 · 后台账号开通、角色与撤会话

Status: 待补充信息
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**外部前置：**核对部署版现有后台账号的权威来源、角色字段及紧急恢复办法，只需结构和脱敏行为，不取密码/校验值。已存在账号服务时适配其数据，不开第二套账号库；仅当部署与本地单超管实现相符时，增加普通账号表。

**文件：**新增 `backend/app/ajazz_admin/{services/admin_accounts.py,repositories/admin_accounts.py,api/routes/admin_accounts.py,contracts/admin_accounts.py}`，修改 `api/routes/auth.py`、`api/dependencies.py`、`ajazz_workbench/main.py`、`tests/test_admin.py`（测试在 `backend/tests/`）。如需本地持久化，再新增 `ajazz_workbench/models/admin_account.py` 与独立 Alembic revision（与 01 协调单 head）；新设 `backend/tests/test_admin_accounts.py`。

**接口（拟新增）：**`GET/POST /api/admin/accounts`，`PATCH /api/admin/accounts/{id}` 启停，`POST /api/admin/accounts/{id}/reset-credential`；`auth/me` 可增补 `role`，保留原 CSRF 字段。服务端单独提供 `require_superadmin`，业务写入保留原 `Writer` 校验。超级管理员延续受控部署初始化/恢复，网页不创建第二位超级管理员。

- [ ] 补管理员钉钉扫码入口、独立回调与授权绑定：由超级管理员为现有后台账号授权并关联企业内稳定身份，不接受按显示名认领。核对实际已注册的后台回调地址，使用与浏览器绑定的一次性登录尝试；回调时复查账号启用和授权状态，成功复用后台会话机制，不使用员工票据、不额外要求密码。用合成身份测试已授权成功、普通员工或其他企业拒绝、扫码中途撤权拒绝、回调重放拒绝。
- [ ] 先写 `test_disabled_admin_cookie_stays_revoked_after_reenable`：普通账号可查业务数据，但直调系统设置被拒；停用后旧 Cookie 不可读写，重新启用亦不能恢复旧会话；重置凭据同样撤销。
- [ ] 红：`python -m pytest -q tests/test_admin_accounts.py`；覆盖恢复账号不可网页停用、跨企业请求、登录限流、CSRF、工作台凭据被拒。
- [ ] 扩展现有管理员会话以绑定企业、独立 actor 和账号授权代次。每次后台请求核验当前状态和代次；管理 API 只返回允许公开的账号元数据。账号写入与撤权版本同一权威事务更新。不得写明文密码、校验值或重置材料到列表或日志，不迁移员工登录。
- [ ] 绿：`python -m pytest -q tests/test_admin_accounts.py tests/test_admin.py tests/test_admin_error_boundary.py`。有已有账号时额外核对升级前后相同身份可登录且权限无扩大，恢复路径需经受控环境验证。
