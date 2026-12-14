# 21 · 管理后台前端验收记录（部分）

## 2026-12-13 · 新本机 HTTPS 入口

[本机验收入口](本机验收入口.md) 对应 `https://127.0.0.1:20443/admin/`，旧版 19443 保留。首个本地候选使用实际构建和不拦截业务请求的 Electron，全部访问同源。[13 项浏览器回执](/private/tmp/ajazz-local-accept.4cgWRdSy/live-verify.log) 覆盖双角色、扫码未配置、各菜单、启停与重置撤会话、概览及窄屏。[跨功能回执](/private/tmp/ajazz-local-accept.4cgWRdSy/flow1.log) 另核对页面改部门模型范围、配个人授权、合成实际调用、员工与部门汇总到同一日志，以及页面上传、发布与撤回 Skill。

以上是首个候选的证据。后续从集成 `b0c7a74f` 重新部署；`588154a0` 只修正两处测试文件，不改变服务实际运行的产物。完整前端 79 项通过；[新版 13 项真实 HTTPS 浏览器检查](/private/tmp/ajazz-local-accept.4cgWRdSy/release-b0c7a74f1f/logs/live-retry-svqamxx9/live.log) 与 [跨功能 5 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-b0c7a74f1f/logs/live-retry-svqamxx9/ui-flow.log) 已通过。独立 QA 当时发现「系统设置 → 后台管理员」缺二级入口。

现已部署 `ebd9d2ea`，补齐二级入口并保留两个设置地址。该版本 [完整前端 80 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/web.log)、[真实 HTTPS 浏览器 13 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/live.log) 及 [跨功能 5 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-ebd9d2ea08/logs/ui-flow.log) 均通过；[独立导航复验](/private/tmp/ajazz-qa.hgQ2ra4j/followup/scenarios.md) 在 1440×900 和 375×812 均通过：双深链、刷新、前进／后退、相邻概览和普通角色零账号请求。原 26 项合计 17 通过、0 失败、9 阻塞，其中未受影响的结果沿用原版证据。目标环境配置、实际钉钉扫码和 12 的视觉定稿都不以本机证据替代。

当前运行 `bfa26500`，从提交重新打包。[前端门禁 83 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/web.log)、[真实浏览器 13 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/live.log) 和 [跨功能 5 项](/private/tmp/ajazz-local-accept.4cgWRdSy/release-bfa2650052/logs/ui-flow.log) 已重跑通过；另有 [3 条隔离 Electron 与 ASGI 联验](/private/tmp/ajazz-local-accept.4cgWRdSy/models/last-merged-joint.log)。[独立增量 QA](/private/tmp/ajazz-qa-filter.yVL6NR7O/scenarios.md) 为 10 项通过、0 项失败、2 项阻塞：实测双角色、同名员工、下钻及空页；同名部门及需受控后端输入的分支只引用隔离自动化证据，不与上一轮的 17 项通过、9 项阻塞相加。

## 2026-12-13 登录、模型管理与用量详情

集成 `4aadc992` 加未提交前端改动。使用真实 React 构建、隔离 Electron、模拟回环 HTTP，以及合成访客与管理员。下方历史 HTTPS 回执对应其记录的版本。

- 登录：访客在 1930×815 的卡片、标签、账号、密码及提交按钮顶部依次为 284、485、547、607、673px。时钟按系统时间走动。背景无重复前景，保留深色可读文字和无副标题的表单。原始分层素材缺失，字体、图标、玻璃底色及补绘波纹仍有差异；见 `/private/tmp/qa12-21.7Qrb2n8F/scenarios.md`，不等同于定稿签收。
- 失败与重试：回归先复现 1280×750 登录错误文字落在首屏外，再检验 401、390×600 放大 125% 的双行 422 完整可见，提交按钮失焦后可回到输入框。见 `/private/tmp/error12.mdM61vII/` 内的 `short-red.log`、`focus-red.log`、`focus-green.log`。
- 模型和用量：模拟延迟读取、失败、切换统计维度、异步补齐部门排行，确认加载反馈与错误、空态不同。早期复现与慢请求验证见 `/private/tmp/visual21.gOLLXgSh/` 及 `/private/tmp/qa21follow.TPAE91FK/scenarios.md`。
- 最新候选的 TypeScript、Vite 及九组 Electron 回归共 61 项通过。精确输入见 `/private/tmp/values21.ns7a6Lls/sources.sha256`，共 77 项。完整日志 `full.log`，12 项故障注入均命中预期失败，见同目录 `mutations-*.log`。此前短屏登录修复的日志与八项变异仍保留在 `/private/tmp/error12.mdM61vII/`。
- 定稿对照已复核。最新 1930×815 固定时钟截图与独立对照使用的候选截图逐字节一致。常用桌面、390px、键盘、表单、缩放、文字对比和减少动态效果见 [登录视觉复验](/private/tmp/qa12-21.7Qrb2n8F/scenarios.md)，短屏告警与重试见 [登录修复复验](/private/tmp/qa12x.kLb9K4mK/verified.log)，登录后的概览缩放见 [概览复验](/private/tmp/qa21zoom.sWGUPV25/verified.log)。
- 用量详情在八种 CSS 视口宽度（312–1930px）完整显示 13 位 Token 数与 `USD 0.00000000000001`。独立复验额外核对 390×600 窗口的 125% 缩放：员工选择框宽 210.4 CSS px，两个末字不同的姓名完整可辨，切换后分别显示 200、800 Token。请求详情滚到底后可读末字段和完整金额，关闭按钮保持可点。模型页的加载、503 和重试恢复均为可用宽度与滚动宽度 300 CSS px。见 [定向复验与截图索引](/private/tmp/qa21values.ywgknUqN/scenarios.md)。

21 的本地构建和视觉对照检查已通过。12 的登录页定稿差异仍待确认，21 的目标环境还需获准管理员扫码、部署版 Magpie 和签名配置证据。

## 历史 HTTPS 回执

**结论：本地可测流程通过；21 未完成。** 已验证版本 `93fbf576`。本地环境为真实 React 构建产物、HTTPS FastAPI、隔离 PostgreSQL／Redis，以及只处理合成请求的回环模型网关。真实浏览器主流程不拦截业务 HTTP。现有账号登录返回的会话未声明角色，因此不能把它计为已验收的普通管理员或超级管理员。

| 场景 | 操作和预期 | 本地观察 | 结论 |
| --- | --- | --- | --- |
| 登录和访问边界 | 未登录直访内部页，不应发业务请求；账号登录后注销，服务端撤会话后下次访问回到登录 | 未登录只访问认证接口；注销返回 204；服务端撤会话后真实业务请求返回 401，页面清除管理界面 | 通过 |
| 窄屏和键盘 | 390px 无页面横向溢出，125% 缩放下登录表单可用，登录标签用键盘切换且焦点可见 | 实际构建验证通过；独立 Chrome 在 375px 验证用量表格只在自身容器滚动 | 通过（所列场景） |
| 权限管理 | 预登记、调部门、停用／恢复后回读；详情链接仅指向所选员工 | 实际界面提交和回读通过，三个详情链接均保留员工过滤 | 通过 |
| 模型管理 | 部门上限内写个人授权；刷新员工票后调用；部门撤权后旧票不得继续调用 | 实际页面写入与回读；新票可调用，部门撤权后旧票被拒；显式空名单与恢复继承可分别保存 | 通过 |
| 用量统计、调用日志 | 同一员工调部门前后分别调用，汇总和下钻应对上同一记录；重复调用不得重复派发 | 员工汇总 1,000 Token，历史部门分别 800／200；下钻对应同一次调用。后端合成请求重试返回 409，未增加调用记录 | 通过 |
| Skill 管理 | 发布签名 ZIP、重复版本拒绝、仅目标部门可下载；撤回使旧入口失效 | 页面发布和撤回均回读成功；后端拒绝重复版本；发布范围和撤回后的旧地址拒绝均有实际 HTTP 证据 | 通过（本机签名） |
| 概览运行指标、网关治理（12 月 11 日补验） | 真实时间窗、单位与固定渠道映射经同源接口回读 | 已从工作目录实际构建：本地专用 Magpie 0.1.5697，三个窗口逐桶核对；浏览器切换趋势指标、键盘查看明细，390px 下查看固定渠道；无浏览器直连 Magpie。见[现场回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/magpie-viz/browser-final.log) | 本地通过；目标部署版尚待核验 |
| 概览看板、费用和历史范围（12 月 11 日补验） | 指标条、消耗分布和模型调用分析；周期含全部；柱状图、折线图、键盘提示和明细表 | 真实 HTTPS 浏览器切到「全部」成功请求同源 `period=all`，显示两个允许公开的模型。隔离测试价产生 `$0.00516` 和 `1 次调用未计价`，390px 下页面无横向溢出。见[现场回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/magpie-viz/browser-dashboard-final.log) | 本地通过 |
| 系统设置与两种管理员角色 | 两种真实角色登录，普通管理员直访拒绝，超管可管理账号并撤会话 | 仅验证未声明角色时隐藏入口、拒绝直访且不请求账号数据；双角色未验证 | 阻塞：08 → 20 |
| 管理员扫码 | 授权人员本人扫码成功；普通员工扫码不获管理权限 | 本地仅有不可用入口，未执行真实扫码 | 阻塞：08 → 14 |

## 证据与未覆盖范围

- [真实浏览器回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/built-browser.log)、[调用汇总回执](/private/tmp/ajazz-admin-mvp.HSCwsq86/workspace-acceptance.skB1hd92/report-fixture.log)、[前端构建和回归](/private/tmp/ajazz-admin-mvp.HSCwsq86/final-workspace-frontend.log)。浏览器网络检查为同源；独立 Chrome 的失败重试用例注入了 503，这一项不算真实上游故障证据。
- [独立 Chrome 只读复核](/private/tmp/ajazz-admin-mvp.HSCwsq86/independent-read-qa.2oBnyniS/observations.json)覆盖筛选、下钻、真实 422 后恢复和窄屏。登录桌面／窄屏对照与 125% 重排属既有分项证据，六菜单完整视觉及权限矩阵尚未签收。
- 09、14、17、20 未满足，不能把此记录当成 21 的最终回执。没有改动生产、没有调用付费供应商。
