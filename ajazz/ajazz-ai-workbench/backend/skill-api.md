# Skill 审核与分发 API

这是员工工作台和管理后台的后端对接约定，不要求客户端与服务端在同一个仓库。服务端先升级到 Alembic `0016_skill_submissions`。该迁移新增提交表，不给历史发布补造提交或审核记录。

部署前须确认 API 已启用平台审计（`AUDIT_ENABLED=true`），审计 worker 正常，Skill 发布签名已配置。不要把管理后台的旧版「上传即发布」界面当作新版后端的验收入口。

## 员工端

所有请求使用已有员工登录会话的 `Authorization: Bearer …`。不发送企业、员工或部门 ID；服务器按当前身份确定归属。不要记录授权头、ZIP、Base64 或驳回理由。

| 请求 | 成功结果 |
| --- | --- |
| `POST /api/workbench/skills/submissions` | JSON 请求体 `{"version":"1.0.0","package_base64":"<ZIP 的标准 Base64>"}`，返回 `201` 和一条提交，状态为 `pending`。无部门参数，上传不等于发布。 |
| `GET /api/workbench/skills/submissions` | `200 {"items":[…]}`，仅本人的提交，最新在前；`rejection_reason` 仅在驳回后有值。 |
| `GET /api/workbench/skills` | `200 {"items":[…]}`，仅当前部门可下载的发布版本，含 `id`、`download_url`、`sha256`、`size_bytes` 及既有签名元数据。历史版本仍在这个目录中。 |
| `GET /api/workbench/skills/{release_id}/download` | ZIP 附件，含 `X-Content-SHA256`。按当前权限再次检查；下架或跨部门即使持有旧链接也返回 `404`。不会禁用已下载副本。 |

上传为 JSON，不是 multipart。ZIP 上限 4 MiB；根目录需有 `SKILL.md`，须通过包结构检查，版本符合 `^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$`。四种提交状态：`pending` 审核中、`published` 已发布、`rejected` 已驳回、`withdrawn` 已下架。`content_passed` 与 `security_passed` 各为 `null`（未审）、`true` 或 `false`，不是额外状态。提交 `id` 与发布 `release_id` 是不同的 ID；只能用后者下载。新提交独立生成 ID，不继承旧结论。上传后如果响应丢失，先刷新本人的提交列表，避免自动重试造成重复提交。

下载时使用目录项的 `id`（它等于那次提交返回的 `release_id`），在同一受信服务地址请求。先比对返回字节与目录项 `size_bytes`、`sha256`，再按已有公司发布签名约定校验；包内自带的内容或未固定来源的公钥不能代替受信签名。未完成校验时不要安装或执行。

## 管理端

前缀 `/api/admin/skills`。沿用已有管理员会话；写操作须同源，携带 `X-CSRF-Token`。平台审计另走超管查询，不随 Skill 管理权限开放。

| 方法与相对路径 | 请求和行为 |
| --- | --- |
| `POST` 根路径 | 与员工使用相同的提交格式。旧客户端即使带 `department_ids` 也只创建提交，不能直接发布。响应现在是 `SubmissionView`，不是发布版本。 |
| `GET /submissions` | 返回本企业提交列表，包内容不在列表响应中。 |
| `GET /submissions/{id}/package` | 下载审核中的原始附件供人工检查；按附件处理，不执行。已结案返回 `404`。 |
| `POST /submissions/{id}/content-review`、`POST /submissions/{id}/security-review` | 分别提交 `{"passed":true}` 或 `{"passed":false}`。同一有权限的管理员可以完成两项。结构检查不算人工审核。 |
| `POST /submissions/{id}/reject` | `{"reason":"需要修改的具体原因"}`，去除首尾空白后须为 1～4096 个字符；退回后重新上传，不覆盖原记录。 |
| `POST /submissions/{id}/publish` | `{"department_ids":["<部门 UUID>"]}`。仅当同一份提交两项审核均通过才签名并发布，返回已发布的提交和 `release_id`。 |
| `GET` 根路径、`POST /{release_id}/withdraw` | 管理发布目录与下架。既有发布无须补审；下架不会删除审计记录。 |

审计中的 `download_skill` 区分两种实际下载：管理员查看待审核附件时，目标为提交 ID；员工领取已发布版本时，目标为发布 ID。跨租户或无权下载的失败记录不携带目标 ID。

常见响应：`401` 会话无效；`403` 无权操作或同源/CSRF 校验失败；`404` 不存在或超出当前可见范围；`409` 状态冲突、缺审核或版本重复；`503` 服务、审计暂存或发布签名暂不可用。请求校验错误按员工/管理路由原有格式返回；不要依赖同一个错误消息结构。对于失败或超时的发布，重新读取提交及发布目录，不要先在客户端显示「已发布」。
