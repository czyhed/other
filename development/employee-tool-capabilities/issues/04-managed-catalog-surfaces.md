# 04: Tool／Skill／MCP 企业目录与两端接入

Status: ready-for-agent
Category: enhancement
Priority: P1
Blocked by: 02

**What to build:** 管理员从后台发布，员工在个人工作台找到适用版本并按需下载安装或进入连接流程。

**Seams:** FastAPI 与管理 Web／员工桌面真实契约、个人目录同步、会话和机器人策略、撤回与审计。

- [ ] 扩展目录到 Tool 和 MCP；管理 Web 接通预览、发布、升级、撤回和记录，支持全员或按部门覆盖。
- [ ] 员工在「技能与工具」按个人身份获取目录及版本校验信息，下载或启用一项真实能力；主会话、新旧机器人及配置入口共用目录。
- [ ] 验证越权访问拒绝、跨部门去重、员工调岗和撤回后同步。目录检查不阻塞基础聊天；MCP 连接、OAuth 与实调用由 07 验收。

## Parent

[员工端工具扩展、设置精简与 Windows 包](../spec.md)
