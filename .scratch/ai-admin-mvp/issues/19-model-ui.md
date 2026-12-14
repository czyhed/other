# 19 · 模型目录、部门上限和员工授权

Status: 待评估
Category: 功能改进
Blocked by: 13, 07

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**新增 `src/pages/ModelsPage.tsx`、`src/features/ModelAccessEditor.tsx`、`src/api/modelAccess.ts`、`tests/models.cjs`。接 07 的 `/api/admin/models` 以及部门／员工 `model-access` 的 GET/PUT。

- [x] 先测部门 A、B 与企业默认 A：默认只用 A；显式 `{B}` 只用 B；显式空为无权，不等于恢复默认。部门撤 B 时个人配置仍可见但不生效；恢复 B 后再按交集显示。后端缺目录时不展示为“全部模型”。
- [x] 提供目录、部门和员工三个入口；部门为上限，员工编辑清楚标明使用默认或自定义。只用完整模型标识提交；提交带期望修订，读回配置、来源和生效名单。409 后展示新版本并请管理员重选；不自动覆盖。无需也不能在此编辑渠道。
- [x] 验收：`npm test -- models`；与 07 核对真实 GET/PUT 和错误回显，最后以员工实际调用验证撤权与重新取票后的授权。网页勾选成功本身不是授权生效证据。

- [ ] 在获准目标环境验证后台手动赋组保存回读、员工模型列表和取票刷新，以及实际调用准入。

- [x] 本地补验：组转个人按拟保存的个人上限放行合法模型；个人转组不可绕过明确部门上限。回读后以工作台模型列表、取票和合成实际派发核对，授权缺失时只接受管理员明确恢复。见 [Electron 与实际 ASGI 联验](/private/tmp/ajazz-local-accept.4cgWRdSy/models/joint-merged.log)。首登入默认组已由 23 在本地实现。`ebd9d2ea` 装机后再次从实际页面写入个人授权与部门上限，回读员工模型票并实际派发，见[跨功能回执](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/ui-flow.log)。目标环境仍待验。

- [x] `bfa26500` 本地回归：仅图像能力的模型保留在目录和授权配置，但不计入实际生效；员工可用列表、模型票与原生／网关准入一致。见[合并候选专项](/private/tmp/ajazz-local-accept.4cgWRdSy/models/last-merged-critical.log)及[前端回归](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/web.log)。

- [x] 本机统一候选 `2f1a198ee2` 实际 HTTPS 复验手动改组、个人授权与部门上限、模型票回读和合成调用。[浏览器回执](/private/tmp/ajazz-local-accept.4cgWRdSy/release-2f1a198ee2/logs/ui-flow.log)

## Comments

- 2026-12-13 现状核查：后台可以创建模型组、手动分配给部门或员工，也能将员工授权恢复为继承企业默认名单。若运维发布的策略配置了 `verified_employee_default`，已核验员工首次获取模型策略时可按该规则获得可用模型，不需要先手动绑组；实际可用范围仍受生效的部门规则和模型目录约束。这个默认规则不是后台模型组。当前没有首次扫码自动绑定某个模型组的实现；网页默认组设置和一次性分配单独跟踪于 [23 号工单](23-first-login-default-model-group.md)。生产只读核对已完成：默认名单覆盖当前目录 33/33 个模型，已存 3 条模型组记录，但当前员工／部门组绑定和授权覆盖均为 0。手动赋组到员工实际调用的生产验收仍待补齐，见[生产策略核对记录](../production-model-policy-check-20261213.md)。

- 2026-12-13 验收核对。原范围的授权配置、回读、冲突、旧票撤权及刷新后调用已在隔离环境通过，见 `qa/live-attempt5.log` 的 S03/S04。生产手动赋组闭环仍待验证，见 [生产策略核对](../production-model-policy-check-20261213.md)。

- 2026-12-13 员工列表字重及分配弹窗滚动追加 [24](24-interface-stability.md)。
