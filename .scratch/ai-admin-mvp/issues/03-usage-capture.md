# 03 · 两条员工推理路径的调用采集

Status: 待评估
Closed: 2026-12-13
Category: 功能改进
Blocked by: 02

## Parent
[AJAZZ AI 管理后台 MVP](../spec.md)

**文件：**修改 `backend/app/ajazz_workbench/api/routes/employee_inference.py`、`api/routes/workbench_auth.py::gateway_call`、`gateway_calls.py`、`hermes_chat.py`（后三项相对同一 Python 包）。复用 `magpie_stream.py` 和 `contracts/gateway_v1.py::TokenUsage` 的可信用量解析；新增 `backend/tests/test_usage_capture.py`。

**接口：**向 02 的 `UsageRecorder.emit(UsageEvent)` 提交已核验身份、名册快照和调用事件。原生路径在核验身份后给这次请求生成一次调用 ID，贯穿准入、转发和结束；`gateway.v1` 保留现有调用 ID 的企业内去重语义。不要按 HTTP 请求 ID、模型名或时间邻近推断归属。

- [x] 先写 `test_native_stream_tracks_employee_without_body`：原生流和非流分别喂合成回执，核对员工、部门、同一调用 ID 和 Token，只存元数据；`test_missing_usage_keeps_valid_native_reply` 验证合法回复无 usage 仍成功、用量未知。
- [x] 红：`python -m pytest -q tests/test_usage_capture.py`。另加网关重复提交、已识别员工被拒但未派发、开始上游请求后中断、工具续轮成为新调用、失败但有可信用量的用例。
- [x] 在授权和转发的真实节点分别区分拒绝、准入预留、已开始上游请求、完成或待核验；不要把 `_RESERVE` 成功直接当成已调用上游。原生链路仅在版本支持时取流式最终 usage；保留原流结束、响应模型别名与错误处理。只转存可信数值，不复制 SSE 原文或原始错误。
- [x] 绿：`python -m pytest -q tests/test_usage_capture.py tests/test_employee_inference.py tests/test_gateway_calls.py tests/test_gateway_stream.py`。确认一次调用有一次派发、一次可信结算；额外采集故障不导致二次调用、重复扣额度或伪造成功。

## Comments

- 2026-12-13 验收核对。两条原生推理路径的隔离实际调用及账本采集已验。`03/red-native-stream.log` 保留采集缺失的原始失败。`preview/acceptance-baseline.log`、`qa/live-attempt5.log` 的 S04/S06 对照流式、缓冲调用和缺回执路径。
