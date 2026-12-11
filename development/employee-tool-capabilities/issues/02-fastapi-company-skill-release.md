# 02: FastAPI 能力发布：先打通公司 Skill

Status: ready-for-agent
Category: enhancement
Priority: P0

**What to build:** 管理员从现有服务发布公司 Skill，获准员工能查看版本、下载与验证，管理员能升级或撤回。

**Seams:** Python 3.12+ / FastAPI 的实际序列化路由、管理员鉴权、在职名册、部门归属、下载校验和审计。

- [ ] 沿用现有 Skill 发布和下载，允许全员或选一个以上部门，并提供发布前覆盖预览、版本升级、撤回及审计查询 API。
- [ ] 用目标、非目标、多部门和调岗员工验证个人目录和受控下载；覆盖重叠去重、撤回和未授权下载拒绝。
- [ ] 记录可复现的 AJAZZ 后端源码基线，再实施和测试；不将无来源或他人的在改文件默认为基线。管理页面接入由 04 验收。

## Parent

[员工端工具扩展、设置精简与 Windows 包](../spec.md)
