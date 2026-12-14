# 12 · 定稿登录页与账号登录门禁

Status: 待人工处理
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**在 `frontend/admin-web/` 修改 `src/App.tsx`、`src/useAdminSession.ts`、`src/EmployeesPage.tsx`、`src/rosterApi.ts`、`src/styles.css`、`package.json`；新增 `src/pages/LoginPage.tsx`、`src/api/adminHttp.ts`、`tests/login.cjs`、`tests/run.cjs`，适配现有 `tests/roster.cjs`。职责是把访客登录从名册页提升到整个应用，保留旧测试对名册读写和错误的断言。

- [x] 先固定交互：启动检查 `/api/admin/auth/me`；未登录只见定稿登录页且业务请求数为零。输入错误留在登录页；成功后进入概览；会话检查出错可重试，退出失败不能宣称已退出。先跑现有 `npm test` 留基线，再用新增 login 场景验证旧应用不满足全局门禁。
- [x] 提供同源 `adminRequest(path, options)`，复用现有请求和同源 Cookie/CSRF 语义，保留 `rosterApi.ts` 的既有对外操作；页面只消费 `useAdminSession()`。提交期间防重复，刷新重新核验。抽出 Electron 测试入口，加载本地构建产物及登录图片；扩展示例原有仅允许 JS/CSS 的素材规则，不允许任意外部资源。
- [x] 按 `ai 管理后台-登录界面.png` 的布局保留标识、背景、居中日期时钟、卡片和双标签。原图不覆盖；避免整张图叠加重复控件、示例账号或固定时刻。原始分层素材不足时记录视觉差异，不把近似图认定为定稿。扫码交互由 14 实现，之前不假装成功。
- [x] `npm test -- login`、`npm test -- roster` 的登录门禁和交互回归通过；窄屏、键盘、错误提示及隔离 FastAPI 账号登录／退出有本地证据。
- [x] 首轮完成 1930×815 定稿对照、时钟从 16:58 到 16:59、键盘与表单、360–390px 和 125% 缩放；当时占位字样实测对比度 6.78:1。
- [x] 修正表单上移，在 1930×815 下复核登录卡片、双标签、账号、密码、提交按钮的位置。单独检查波纹背景，无可辨认的前景残影；复验真实时钟、空账号和无副标题，调整后占位文字最低实测对比度 6.36:1。

- [x] 登录失败回归：1280×750 的账号错误与 390×600 放大 125% 的双行格式错误均完整可见；提交按钮禁用导致失焦时，失败后恢复到可更正的输入框。

- [x] 本地回归验证账号登录被限流时保留登录页，并给出等待后重试提示；校验输入和错误后的焦点仍可操作。证据：[合并后前端全量](/private/tmp/ajazz-local-accept.4cgWRdSy/login/post-merge-npm-test.log)。此项不代表定稿签收。

- [x] 2026-12-14 隔离实现与验证。重新对齐日期时钟、徽标、玻璃卡片和图标。已核对 1930×815、360px 和 125% 缩放，登录占位提示最低实测对比度 6.20∶1。波纹、玻璃纹理和字体表现仍有可见差异，等待定稿签收。[对照图](/private/tmp/login12-visual.4ziauhIx/reference-before-after.png) · [前端回归](/private/tmp/login12-visual.4ziauhIx/full.log)

## Comments

2026-12-13 独立核对 `af40e4831f` 的本机 HTTPS。1930×815 下访客表单为空，请求仅有会话检查，双标签正常显示。波纹重建、卡片细节、字形及标识图标与定稿仍有差异。见[实际截图](/private/tmp/ajazz-mvp-final.Xb2gEC9O/qa-overview/12-login-current-1930x815.png)和[浏览器回执](/private/tmp/ajazz-mvp-final.Xb2gEC9O/qa-overview/qa-results.json)。定稿签收保留待验。

- 2026-12-13 验收核对。登录门禁、同源请求、窄屏和键盘交互有本地实现及回归，账号登录和退出已用隔离 HTTPS 验证。见 `12/baseline-npm-test.log`、`12/red-global-gate.log`、`brand-browser.log`。已对照原图和旧版 1930×815 固定时钟截图：品牌、居中时钟、卡片与双标签布局一致；波纹走向、卡片底色、输入框对比度及示例字样不同。截图不对应当前移除副标题和调整样式的工作树，仍需用当前候选复核，不能当作最终视觉签收。

- 2026-12-13 独立本地视觉复验：当前候选固定时钟对照已完成。整体品牌、时钟、卡片和双标签布局保留；波纹轮廓、透明度、色彩、锁图标不同，移除副标题后标签与按钮比参考高约 26–27px。素材差异下不把近似页面标记成定稿通过。 证据：`/private/tmp/ui-qa.LmO0f6mM/scenarios.md`。

- 2026-12-13 修复与独立跟进：标签、提交按钮回到 y=485／673，卡片和控件中心 x=965。未覆盖原稿或嵌入示例账号。短屏回归先确认错误文字落在视口外，修复后 1280×750 点击和 Enter 的提示均位于 y=701–738；390×600 放大 125% 的双行提示位于 y=410–468（视口高 480）。连续失败、焦点恢复及纠错登录已实测。见 `/private/tmp/qa12-21.7Qrb2n8F/` 的定稿对照和 `/private/tmp/qa12x.kLb9K4mK/verified.log`。保留深色文字、无副标题；原稿与当前卡片水平位置约差 3px，时钟字形高度位置约差 4px，图标和重建玻璃波纹并非原始分层素材，定稿待确认。

- 2026-12-13 最新构建的固定时钟截图与独立视觉对照使用的截图逐字节一致。完整定稿项仍待确认。见[原稿与实现对照](/private/tmp/qa12-21.7Qrb2n8F/reference-left-current-right.png)和[最新登录页](/private/tmp/values21.ns7a6Lls/shots/login-1930x815.png)。
