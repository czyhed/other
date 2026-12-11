# 13 · 后台壳、六菜单与角色导航

Status: 待评估
Category: 功能改进
Blocked by: 12

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**修改 `src/App.tsx`、`src/styles.css`、`src/useAdminSession.ts`；新增 `src/shell/AdminShell.tsx`、`src/shell/navigation.ts`、`src/components/DataState.tsx`、`tests/shell.cjs`。导航使用可恢复的应用内地址（建议 hash），不要求部署方先配 history 回退。

- [ ] 先测超级管理员看六菜单、普通管理员看前五个，普通管理员直接打开系统设置地址也不挂载页面或查询账号。未知角色不得推定为超管。角色字段取自与 08 约定的 `auth/me` 响应，不根据用户名猜测；旧接口尚未返回角色时不开放管理账号入口。
- [ ] 将静态展示从 `App.tsx` 拆至各业务页。统一侧栏和标题，平台概览含运行概况、用量统计、AI 调用日志；导航支持深链与返回。默认概览；会话失效后中断挂起请求、清空先前账号数据。数据页统一处理 loading、empty、unavailable、forbidden；未联调页明确不可用，不能复用静态数字。
- [ ] 建立 Apple 风格的公共排版、间距、材质、按钮与焦点样式；桌面表格与窄屏筛选可操作。只在登录视觉有依据的位置使用玻璃材质，不影响业务数据对比度。
- [ ] 验收：`npm test -- shell`，再跑 `npm test -- login`。测试访问受限页、后退、刷新、权限变化和 401 后旧请求晚到。前端隐藏菜单不能替代 08/21 的后端拒绝测试。
