# 07: 公司 MCP 调用与个人 OAuth

Status: ready-for-agent
Category: enhancement
Priority: P1
Blocked by: 03, 04

**What to build:** 员工实际使用公司批准的本地和远程 MCP，并在需要时完成自己的连接授权。

**Seams:** 本机受管进程、远端 HTTP、工具发现筛选、个人 OAuth、执行授权和撤回。

- [ ] 演示一个本机 stdio 服务（包括需 Node 的按需路径）与一个远端 HTTP 服务；已发布的工具能调用，未发布或新发现但未审核的工具不可调用。
- [ ] 验证个人 OAuth 的成功、取消、过期和重连，凭据与连接按员工隔离。
- [ ] 验证撤回后阻止调用并回收归属明确的连接或进程；需要即时拒绝的远程操作由执行服务当次校验，业务数据权限仍在对应系统。

## Parent

[员工端工具扩展、设置精简与 Windows 包](../spec.md)
