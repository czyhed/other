# 12 · 定稿登录页与账号登录门禁

Status: 待 AI 处理
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**在 `frontend/admin-web/` 修改 `src/App.tsx`、`src/useAdminSession.ts`、`src/EmployeesPage.tsx`、`src/rosterApi.ts`、`src/styles.css`、`package.json`；新增 `src/pages/LoginPage.tsx`、`src/api/adminHttp.ts`、`tests/login.cjs`、`tests/run.cjs`，适配现有 `tests/roster.cjs`。职责是把访客登录从名册页提升到整个应用，保留旧测试对名册读写和错误的断言。

- [ ] 先固定交互：启动检查 `/api/admin/auth/me`；未登录只见定稿登录页且业务请求数为零。输入错误留在登录页；成功后进入概览；会话检查出错可重试，退出失败不能宣称已退出。先跑现有 `npm test` 留基线，再用新增 login 场景验证旧应用不满足全局门禁。
- [ ] 提供同源 `adminRequest(path, options)`，复用现有请求和同源 Cookie/CSRF 语义，保留 `rosterApi.ts` 的既有对外操作；页面只消费 `useAdminSession()`。提交期间防重复，刷新重新核验。抽出 Electron 测试入口，加载本地构建产物及登录图片；扩展示例原有仅允许 JS/CSS 的素材规则，不允许任意外部资源。
- [ ] 按 `ai 管理后台-登录界面.png` 的布局保留标识、背景、居中日期时钟、卡片和双标签。原图不覆盖；避免整张图叠加重复控件、示例账号或固定时刻。原始分层素材不足时记录视觉差异，不把近似图认定为定稿。扫码交互由 14 实现，之前不假装成功。
- [ ] 验收：`npm test -- login` 和 `npm test -- roster`。在 1930×815 固定测试时钟对照定稿；另测窄屏、键盘登录、错误提示和表单可读性。使用隔离 FastAPI 验证账号登录和退出。此卡完成不等于扫码已验收。
