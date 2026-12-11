# 19 · 模型目录、部门上限和员工授权

Status: 待评估
Category: 功能改进
Blocked by: 13, 07

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**新增 `src/pages/ModelsPage.tsx`、`src/features/ModelAccessEditor.tsx`、`src/api/modelAccess.ts`、`tests/models.cjs`。接 07 的 `/api/admin/models` 以及部门／员工 `model-access` 的 GET/PUT。

- [ ] 先测部门 A、B 与企业默认 A：默认只用 A；显式 `{B}` 只用 B；显式空为无权，不等于恢复默认。部门撤 B 时个人配置仍可见但不生效；恢复 B 后再按交集显示。后端缺目录时不展示为“全部模型”。
- [ ] 提供目录、部门和员工三个入口；部门为上限，员工编辑清楚标明使用默认或自定义。只用完整模型标识提交；提交带期望修订，读回配置、来源和生效名单。409 后展示新版本并请管理员重选；不自动覆盖。无需也不能在此编辑渠道。
- [ ] 验收：`npm test -- models`；与 07 核对真实 GET/PUT 和错误回显，最后以员工实际调用验证撤权与重新取票后的授权。网页勾选成功本身不是授权生效证据。
