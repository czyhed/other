# 17 · 平台运行概况与只读网关治理

Status: 待评估
Closed: 2026-12-14
Category: 功能改进
Blocked by: 13, 05

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**新增 `src/pages/OverviewPage.tsx`、`src/pages/GatewayPage.tsx`、`src/api/gateway.ts`、`tests/gateway.cjs`。接 05 的同源 `GET /api/admin/overview`、`GET /api/admin/gateway/channels`。本卡包含两个页面，因为共用一份部署版监控接口核对结果，但不把渠道配置和请求统计混在一起。

- [x] 先测成功响应、真实零、部分指标缺失、过期快照、超时和不可隔离的共享实例；不能从空值推导 0% 或“健康”。
- [x] 本地实现并验证：概览按指标条、消耗分布、模型调用分析排布。保留 V3 的今天、近 7 天、近 30 天、自选日期，默认今天。按 2026-12-11 设计反馈，数据表使用可关闭／Escape 退出的悬浮模态弹窗，不在图表下方展开。预设周期显示 Magpie 的读取时间、单位及已核实的量、质量和计价覆盖；自选日期走最近 30 天内的 AJAZZ 账本，不展示 Magpie 自选区间费用。「全部历史」入口延期，既有后端 `period=all` 保留，不是本卡收口条件。费用（USD）独立绘图，模型分析只使用允许公开的模型聚合。网关页使用固定的配置映射并保持只读。浏览器仅请求同源管理接口。
- [x] `5aaeb09e15` 的 `npm test -- telemetry` 覆盖柱状图、面积图和折线图，以及模型调用趋势、次数分布和排行。未配置、无范围证据和异常状态均有回归。[隔离浏览器专项](/private/tmp/ajazz-mvp-final.Xb2gEC9O/disclosure-green.log)
- [x] 随 05 在目标环境用同一受控时间窗口核对实际概览响应、渠道映射、费用和用量覆盖，记录缺失字段与未计价行为。

- [x] 当前候选的概览今日／近 7 天／近 30 天及自选日期、柱状／面积／折线、模型分析、零值与缺失状态、表格悬浮与 Escape 关闭通过隔离浏览器复验。

- [x] 上游渠道列表保留只读映射及刷新，无编辑入口；两个 30 天概览表滚动到底后，关闭按钮仍可点击，Escape 可关闭并恢复焦点。1440×900、390×844 均通过。

- [x] `20443` 首个隔离候选实际浏览器验证三种 Magpie 预设、公开模型与仅 AJAZZ 账本的自选日期；在同一专用本机实例逐桶核对合法字段及单位。证据：[浏览器](/private/tmp/ajazz-local-accept.4cgWRdSy/live-verify.log)、[原始指标与管理投影](/private/tmp/ajazz-local-accept.4cgWRdSy/monitor-retest.log)。目标映射仍由 05 验收。

- [x] `ebd9d2ea` 再次核对真实本机 Magpie 的今天、近 7 天和近 30 天：时间桶、Token、USD、未计价用量、质量指标及公开模型汇总。固定渠道保持只读。见[原始指标与管理投影](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/monitor.log)；不替代目标口径。

- [x] `af40e4831f` 独立本机 HTTPS 核对同次浏览器请求与响应。实际界面默认今天，今天／7 天／30 天的 USD 分桶和自选日期的账本 Token 分桶与响应一致，读取时间、已验证的零值／缺失值和固定只读渠道正常。此次样本未验证非零 USD 与逐模型实数，生产口径随 05 验收。默认周期的初次键盘提示探针未通过；在 `5aaeb09e15` 上用 Tab 复验，获得对应分桶的时间和金额提示。[浏览器回执](/private/tmp/ajazz-mvp-final.Xb2gEC9O/qa-overview/qa-results.json) · [Tab 复验](/private/tmp/ajazz-local-accept.4cgWRdSy/release-5aaeb09e15/shots-final.8UPZeeWC/overview-keyboard.json)

- [x] 2026-12-14 隔离实现与验证。用生产模式的私有 reader 在隔离 Docker 环境验证固定渠道、四个预设统计周期和上游真实零值。目标用量和金额口径随 05 验收。[隔离演练](/private/tmp/ajazz-finish.41nY3nLw/socket-green.log)

## Comments

- 2026-12-13 验收核对。三种预设、自选区间、图表类型和数据表交互均已有本地验证。见 `brand-browser.log`、`usage-dialog-layout-full.log`。目标 Magpie 权威指标、固定渠道映射及完整视觉对照仍待验。

- 2026-12-13 独立本地视觉复验：当前候选与干净 HEAD 都复现上游路由的「编辑渠道」弹窗；保存虽禁用，但只读验收不通过。30 天概览表滚动到底时关闭按钮离开可见区域，Escape 仍能关闭。目标 Magpie 证据另待。 证据：`/private/tmp/ui-qa.LmO0f6mM/scenarios.md`。

- 2026-12-13 修复复验：上述两项先失败、修复后通过，反向变异均被捕获；完整前端 59 项（含 8 项遥测）通过，证据：`/private/tmp/qa17.boypdJKc/verified.log`。只使用隔离循环地址数据，目标 Magpie 字段、企业范围与固定渠道映射需待 05 验证；整卡仍打开。

- 2026-12-13 新增 [25](25-gateway-governance.md) 验收方案 B 的写入与实际员工推理联动，本卡保留只读映射与目标证据。

- 2026-12-14 关闭。05 已核对生产三个预设窗口及固定映射，AJAZZ API 通过私有套接字读到匹配的时间单位和美元字段。今天缺成功率、平均首 Token 耗时和计时样本数，均保留缺失语义。近 7 天及近 30 天上述字段可用，三窗未计价次数为零。发布候选浏览器回归已覆盖缺值、真实零、价格和固定渠道。自选日期依赖 AJAZZ 账本，生产入库问题由 [04](04-usage-query.md) 跟踪。登录后全站联验保留在 21。
