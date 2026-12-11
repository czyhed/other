# 15 · 权限管理：复用员工名册

Status: 待评估
Category: 功能改进
Blocked by: 13

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**复用 `src/EmployeesPage.tsx`、`src/rosterApi.ts`、`tests/roster.cjs`；在 13 的导航增加 `employeeId` 目标筛选。不要为了改外观重写已有预登记、改部门、启停和核验字段语义。

- [ ] 保留现有测试：新增 201 与复用 200、写后重新读取、分页、改部门、停用/恢复、核验态不被后台修改。先在旧行为上留基线，再测按员工 ID 跳转的新增需求。
- [ ] 名册置于「权限管理」，分页与部门同源读取。员工行可打开个人信息、用量、调用日志和模型管理；只传必要的筛选标识，不在名册另设模型授权编辑器。目标功能未接入时明确其状态，禁止显示演示详情。
- [ ] 验收：`npm test -- roster`；以现有 `GET /api/admin/departments`、`GET/POST /api/admin/employees`、`PATCH /api/admin/employees/{id}` 回读为准。与隔离后端验证跨页、错误回滚、重复预登记、不因同名而混同员工，以及会话过期。
