# 26 · Magpie 原生脱敏观测

Status: 待补充信息
Category: 功能改进

## Parent

[AJAZZ AI 管理后台 MVP](../spec.md)

## 实施与验收

- [x] 本机确认已安装 Magpie 的 Web 监听器提供原生统计、列表和详情。合成请求实际经同一 Magpie 的推理入口生成记录，推理端口访问观测路径返回 404。
- [x] AJAZZ 管理员可按 7 天、30 天读取总览，可按来源、供应商、命中来源和类型筛选并分页下钻。接口测试覆盖员工拒绝、企业绑定、真实空态、实例故障和缺失记录。只公开统计、元数据及遮盖标记。
- [x] 浏览器联验趋势、筛选、分页、详情、桌面与窄屏。通过本机 HTTPS 从工作台合成请求核对同一个 Magpie 的脱敏数据。
- [x] 本机 `9689e1db38` 保留四项指标和 7／30 天趋势图，移出图内每日数据入口和明细。桌面、窄屏及实际 HTTPS 回归通过。[专项日志](/private/tmp/ajazz-local-accept.4cgWRdSy/release-9689e1db38/logs/masking-browser.log)
- [x] 本机 `d8e51920f2` 当天请求列表按日期分组，点击整行切换到独立详情页。顶部显示返回、时间、前后条与五步处理过程，左侧请求内容可折叠未变部分，右侧展示命中方式、位置和还原。返回保留原列表位置、周期和筛选。
- [x] 本地接口覆盖超级管理员按单条请求查看厂商正文和还原映射、普通管理员直接请求返回 403、跨企业和错配记录拒绝、被拦截或过期的正文缺失。审计仅保留操作信息。
- [x] 本机验收双侧汇总流向和动效、点击节点及清除筛选、按请求／命中值切换、15 秒静默刷新。隐藏页面、查看详情或离开页签暂停读取，历史分页保持。图中流线只代表两侧独立汇总，不表示逐条路由关联。
- [x] 当前快照树 `5aaeb09e15` 通过 89 项 Electron 检查与 6 项实际 HTTPS 专项。刷新并发时保留已选记录，过多节点可展开计数。从详情返回保留统计展开、行焦点和滚动位置；历史分页和取消后的响应另经隔离浏览器回归。[实际 HTTPS 回执](/private/tmp/ajazz-local-accept.4cgWRdSy/release-5aaeb09e15/shots-final.8UPZeeWC/checks.log) · [窄屏返回截图](/private/tmp/ajazz-local-accept.4cgWRdSy/release-5aaeb09e15/shots-final.8UPZeeWC/return-expanded-narrow.png) · [浏览器回归](/private/tmp/ajazz-local-accept.4cgWRdSy/release-5aaeb09e15/logs/web.log)
- [ ] 对照已确认参考图签收完整布局与动效。
- [ ] 在获准目标环境核对部署版原生契约、企业范围和管理员观测。合成请求核对普通管理员只读遮盖后的详情，超级管理员可另读员工原文、供应商正文和对照。覆盖直接接口拒绝、跨企业记录拒绝、角色变化与正文缺失；记录只保留操作元数据。原值搜索待确认。
- [x] 2026-12-14 核对 [27 · 生产 Magpie 原生 Web](27-magpie-native-web.md) 的回环 3430 部署与公网隔离证据。
- [x] 核对 [05](05-magpie-read.md) 的独立只读契约和目标企业范围。

- [x] 2026-12-14 隔离实现与验证。补齐目标部署所需的私有只读入口。隔离原生镜像验证空态和服务重启恢复，Unix 套接字回归覆盖合成记录、遮盖详情、角色拒绝与单条正文映射。现网定制镜像上的两角色和参考图签收继续待验。[隔离演练](/private/tmp/ajazz-finish.41nY3nLw/socket-green.log)

- [x] 本机统一候选 `2f1a198ee2` 实际 HTTPS 六项专项通过，包括静默刷新、节点筛选、独立详情、滚动及焦点恢复、两种角色和固定渠道。[HTTPS 回执](/private/tmp/ajazz-local-accept.4cgWRdSy/release-2f1a198ee2/shots-unified-2bu43tnx/checks.log)

- [x] 本机 `3b56ac9ea4` 实际 HTTPS 重新核对请求对照。桌面左右等宽且竖线贯通每段正文，390 像素窄屏上下排列。检验合成 `TERM` 详情显示「脱敏词」、两种角色及退回焦点。 [HTTPS 回执](/private/tmp/ajazz-28.q33BXQgD/compare-live.log) · [桌面](/private/tmp/ajazz-28.q33BXQgD/comparison/compare-desktop.png) · [窄屏](/private/tmp/ajazz-28.q33BXQgD/comparison/detail-narrow.png)

## Comments

- 2026-12-13 本地 HTTPS 专项使用两条真实进入隔离 Magpie 的合成请求。已验整行进入、上／下条、返回、厂商正文、按标记还原、对照、折叠与命中定位，普通角色直接读取正文返回 403。689 项后端和 88 项前端检查通过。[双角色记录](/private/tmp/ajazz-local-accept.4cgWRdSy/release-d8e51920f2/shots-details-h4mkljq_/checks.log)

- 2026-12-13 用户要求直接复用 Magpie 脱敏观测接口。加密凭据、员工原文和命中原值保留在原系统的权限边界内。

- 2026-12-13 本机 HTTPS 预览 `1c1b27ea08` 已通过 687 项后端和 88 项 Electron 检查。合成员工正常调用在同一 Magpie 生成脱敏记录，已从后台核对总览、筛选、窄屏详情及隐藏原文。[实际 HTTPS 调用](/private/tmp/ajazz-local-accept.4cgWRdSy/release-1c1b27ea08/logs/masking-live.log)和[浏览器联验](/private/tmp/ajazz-local-accept.4cgWRdSy/release-1c1b27ea08/logs/masking-browser-verified.log)。目标环境的 Web 监听器与企业范围待核验。

- 2026-12-14 05 的专用企业范围与只读契约已在生产核对。生产普通管理员账号来源尚未启用，双角色详情权限和完整布局动效仍待验。
