# 11 · 可选等价重构：企业 Skill 发布与撤回

Status: 待评估
Closed: 2026-12-13
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**触发：**维护已有 Skill 接口或新增版本管理时再选。可不依赖 10，不以纯目录整齐为发布条件。

**文件与接口：**在 `backend/app/ajazz_admin/` 将 `api/routes/company_skills.py` 中的管理编排移至 `services/company_skills.py`，SQL 移至 `repositories/company_skills.py`；保留 `ajazz_workbench/models/company_skill.py` 与 `ajazz_workbench/company_skills.py` 的包检查和签名实现。Service 提供 `publish(enterprise, data, signer)`、`withdraw(enterprise, release_id)`；路由保留身份、CSRF、状态码及下载响应。发布记录和撤回状态的事务归 Service，仓储保留企业/部门条件与行锁。

- [x] 先跑 `python -m pytest -q tests/test_company_skill_routes.py tests/test_company_skills.py`；用现有测试锁定发布成功、签名未配置、重复版本 409、跨企业/部门拒绝、撤回后禁止下载。
- [x] 先移发布/撤回的查询和事务，再让管理员列表及员工目录复用查询；不把员工可下载范围和管理员可列出范围合并为不加限制的通用列表接口。已具有独立职责的包解析与签名函数不再包装一层。
- [x] 验收：同一组测试全部通过；合成 ZIP 的签名验证和授权下载契约不变，旧版本不可覆盖，已撤回内容不再从员工端返回，无数据迁移、无线上发布。

## Comments

- 2026-12-13 验收核对。企业 Skill 分层及契约回归已通过。见 `11/02-baseline-db.log`、`11/05-skill-layering.log` 和 `preview/acceptance-baseline.log` 的实际签名发布、授权下载及撤回。
