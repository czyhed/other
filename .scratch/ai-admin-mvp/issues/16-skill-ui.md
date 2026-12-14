# 16 · 企业 Skill 列表、发布和撤回

Status: 待评估
Closed: 2026-12-13
Category: 功能改进
Blocked by: 13

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**新增 `src/pages/SkillsPage.tsx`、`src/api/skills.ts`、`tests/skills.cjs`。复用 `adminRequest` 和现有部门接口；接 `GET/POST /api/admin/skills`、`POST /api/admin/skills/{id}/withdraw`。

- [x] 先测选择原生 ZIP、版本和至少一个部门；按现有契约发送 `package_base64`、`version`、`department_ids`。测试不支持文件、重复提交、版本冲突和服务端签名未配置；不把 ZIP 内容打印到日志。
- [x] 展示版本、部门、状态与发布时间。发布前让管理员核对版本和范围；撤回前确认目标；成功后重新读列表。409 不能变成覆盖已有版本，503 不显示发布成功。
- [x] 验收：`npm test -- skills`；合成 ZIP 对隔离后端发布后，目标部门员工能看到，其他部门不能获取，撤回后原受控下载拒绝。最后两项用员工端现有契约核验，不拿管理员列表冒充下发验收。

## Comments

- 2026-12-13 验收核对。隔离浏览器与实际后端通过 ZIP 校验、签名发布、重复版本拒绝、目标部门下载、撤回及旧链接拒绝。见 `qa/live-attempt5.log` 的 S05 和 `usage-dialog-layout-full.log`。
