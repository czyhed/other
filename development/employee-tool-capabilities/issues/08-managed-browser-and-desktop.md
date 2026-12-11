# 08: 受管浏览器自动化与 Windows 桌面控制

Status: ready-for-agent
Category: enhancement
Priority: P1
Blocked by: 03, 04

**What to build:** 员工获准后在受控测试网页完成浏览器操作，并能批准、停止或接管 Windows 上的桌面操作。

**Seams:** 按需 Chromium 及独立会话端点、受控测试网页、受支持的 CUA 驱动、审批与人工接管。

- [ ] 浏览器在独立且限权的工作区会话中打开页面、定位、点击、读取和处理对话框，不暴露普通浏览器资料或其他进程端点。
- [ ] 原有可执行宿主 Python 的 browser_exec 不直接开放；员工终端与通用代码执行继续关闭。
- [ ] 通过实际支持的 Windows 驱动验证桌面操作、同意、拒绝、停止和人工接管。

## Parent

[员工端工具扩展、设置精简与 Windows 包](../spec.md)
