# 05: 跨会话检索与网页正文提取

Status: ready-for-agent
Category: enhancement
Priority: P1
Blocked by: 03, 04

**What to build:** 员工从主会话或机器人实际检索可读的本机历史，并提取公开网页正文。

**Seams:** 本机历史及 profile 隔离、公开网页提取服务、员工工具调用与错误结果。

- [ ] 会话检索复用本机历史，只返回当前员工和 profile 有权限的内容；测试跨账号、跨员工和跨 profile 越权被拒绝。
- [ ] 使用企业选定的正文提取服务，对公开 URL 返回正文和来源；错误可读，不能用现有公开搜索冒充正文提取。
- [ ] 在主会话和机器人观察两项的真实结果，保留既有搜索行为。

## Parent

[员工端工具扩展、设置精简与 Windows 包](../spec.md)
