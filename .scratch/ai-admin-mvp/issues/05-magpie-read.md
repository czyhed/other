# 05 · 平台概览与固定渠道的只读适配

Status: 待补充信息
Closed: 2026-12-14
Category: 功能改进

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**外部前置：**取得部署版本、获准只读的指标与渠道映射契约、企业隔离方式和脱敏示例。未证实就保留阻塞；不能把 `/v1/models` 或数据库就绪当作上游健康、渠道映射或用量证明。

**文件：**在 `backend/app/ajazz_admin/` 新增 `adapters/magpie_admin.py`、`services/gateway_overview.py`、`contracts/gateway_overview.py`、`api/routes/admin_gateway.py`；按需扩展 `ajazz_workbench/config.py`、`ajazz_workbench/main.py`，新增 `backend/tests/test_admin_gateway.py`。无报表落库需求，不建立空仓储或 ORM 表。

**接口（拟新增）：**`GET /api/admin/overview`（指标、单位、时间窗、数据截至和可用性）、`GET /api/admin/gateway/channels`（允许公开的渠道 ID 和已核实的模型映射）。`MagpieAdminReader.metrics(window)` 与 `channel_models()` 只接收固定连接配置，不接受用户指定上游 URL。

- [x] 先用部署版脱敏契约写 `test_shared_instance_without_scope_returns_unavailable`：无法隔离共享实例时不返回全局值；测试渠道响应投影只包含白名单字段，零用量与上游 403/超时的结果不同。
- [x] 红：`python -m pytest -q tests/test_admin_gateway.py`。
- [x] 用独立只读能力访问私网，复用 AJAZZ 管理会话，按部署版实际字段映射；既不把管理凭据交给浏览器，也不把推理凭据扩大为管理员权限。不增加管理渠道或付费探测操作。
- [x] 绿：同一命令通过，并在已获准的受控环境比对响应范围与指标单位。模拟通过只能标记隔离验收；缺少权威映射不宣称网关治理已接通。

- [x] 本机受控验收：专用 Magpie 的今天／近 7 天／近 30 天与管理后台 HTTPS 逐桶比对小时／日单位、调用数与 Token、USD、未计价次数、首 Token 毫秒与缺失指标，以及仅公开两个合成模型；证据见 [本地对照日志](/private/tmp/ajazz-local-accept.4cgWRdSy/monitor-retest.log)。不替代上述部署版前置。

- [x] 2026-12-14 隔离实现与验证。完成生产模式的私有 Unix 套接字只读入口，套接字目录仅同 UID 的 API 与 reader 可访问。五服务隔离 Docker 演练使用公开 Magpie v0.1.6388，核对四个周期的真实零值、企业不匹配拒绝、渠道白名单、7／30 天脱敏空态、API 无 Web 密钥挂载与 reader 重启恢复。API 与 reader 使用缓存基础镜像加当前源码只读挂载。[隔离演练](/private/tmp/ajazz-finish.41nY3nLw/socket-green.log)。目标定制版契约、非零指标口径与企业专用范围仍待核对。

## Comments

- 2026-12-13 验收核对。原始红灯见 `monitor-03-red.log`。独立只读适配及共享实例拒绝已有本地实现和回归，生产部署版的只读权限、数据范围和模型渠道映射仍待核实。

- 2026-12-13 方案 B 仅以实际证据核对固定渠道。治理策略及本机调用行为见 [25](25-gateway-governance.md)，本卡目标环境的只读验收继续独立跟踪。

- 2026-12-14 关闭。发布候选全量后端测试 712 项通过，覆盖 `test_admin_gateway.py` 的企业范围、白名单、零值和上游错误。`20261214-04` 已验证单企业绑定和私有 Reader。北京时间 14:32–14:33，从生产 Reader 对比原生 Magpie 与私有套接字响应，今天 24 个小时桶、近 7 天及近 30 天各日桶的时间窗、调用、输入／输出 Token、美元金额和未计价次数逐桶及汇总一致。近 7 天及近 30 天有非零用量与费用。未计价次数均为零，非零未计价由隔离回归覆盖。生产 API 服务层再次读取三个窗口均可用，映射与发布白名单一致，5 个供应商共 33 个模型，仍经同一固定入口。未发起模型调用。
