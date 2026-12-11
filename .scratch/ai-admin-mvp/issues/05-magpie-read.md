# 05 · 平台概览与固定渠道的只读适配

Status: 待补充信息
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**外部前置：**取得部署版本、获准只读的指标与渠道映射契约、企业隔离方式和脱敏示例。未证实就保留阻塞；不能把 `/v1/models` 或数据库就绪当作上游健康、渠道映射或用量证明。

**文件：**在 `backend/app/ajazz_admin/` 新增 `adapters/magpie_admin.py`、`services/gateway_overview.py`、`contracts/gateway_overview.py`、`api/routes/admin_gateway.py`；按需扩展 `ajazz_workbench/config.py`、`ajazz_workbench/main.py`，新增 `backend/tests/test_admin_gateway.py`。无报表落库需求，不建立空仓储或 ORM 表。

**接口（拟新增）：**`GET /api/admin/overview`（指标、单位、时间窗、数据截至和可用性）、`GET /api/admin/gateway/channels`（允许公开的渠道 ID 和已核实的模型映射）。`MagpieAdminReader.metrics(window)` 与 `channel_models()` 只接收固定连接配置，不接受用户指定上游 URL。

- [ ] 先用部署版脱敏契约写 `test_shared_instance_without_scope_returns_unavailable`：无法隔离共享实例时不返回全局值；测试渠道响应投影只包含白名单字段，零用量与上游 403/超时的结果不同。
- [ ] 红：`python -m pytest -q tests/test_admin_gateway.py`。
- [ ] 用独立只读能力访问私网，复用 AJAZZ 管理会话，按部署版实际字段映射；既不把管理凭据交给浏览器，也不把推理凭据扩大为管理员权限。不增加管理渠道或付费探测操作。
- [ ] 绿：同一命令通过，并在已获准的受控环境比对响应范围与指标单位。模拟通过只能标记隔离验收；缺少权威映射不宣称网关治理已接通。
