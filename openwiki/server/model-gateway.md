---
type: workflow
title: 企业模型调用与流式转发
description: 追踪员工模型凭据、当前模型目录、部门规则与 Redis 原子预留到 Magpie 的调用，区分原生聊天与 gateway.v1 的流式完成和用量对账语义。
tags: [inference, gateway, streaming, policy, accounting]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T06:02:18.387Z
sources:
  - id: openwiki-source-a8bc8dd13fda9c543748e5d5
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/api/routes/employee_inference.py
  - id: openwiki-source-4e36cde6cf9be2ed08305821
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/auth_store.py
  - id: openwiki-source-c036edbd3d9a3f14a449893e
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/gateway_calls.py
  - id: openwiki-source-9ffbce56ccc460d3fba1f76c
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/gateway_deployment.py
  - id: openwiki-source-1911e915146e041609738ff9
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/hermes_chat.py
  - id: openwiki-source-5686a385a2a98cc5d5395fba
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/magpie_stream.py
  - id: openwiki-source-c22f5536b0d5043ef192303b
    resource: repo://ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/model_policy.py
  - id: openwiki-source-4d7ee756ce40dacb9cd72b83
    resource: repo://ajazz/ajazz-ai-workbench/backend/tests/test_employee_chat_replay.py
  - id: openwiki-source-be4fb1fe1c211b350a0f7b56
    resource: repo://ajazz/ajazz-ai-workbench/deploy/server/README.md
generated: { by: "claude-code", at: "2026-12-07T06:02:18.387Z" }
---

# 企业模型调用与流式转发

本页后端路径相对于 `ajazz/ajazz-ai-workbench/backend/app/ajazz_workbench/`。员工登录及父会话规则见[身份与管理](identity-and-admin.md)，本机运行环境见[员工运行时](../client/employee-runtime.md)。

## 三层网关的职责

```text
员工桌面 → Hermes 本机受管网关／Agent／工具
         → 企业 HTTPS FastAPI
           [员工身份、模型授权、部门规则、脱敏、次数准入]
         → 服务器 Magpie /v1/chat/completions
         → 模型供应商
```

Hermes 本机网关执行员工 Agent 和工具；FastAPI 是企业身份及调用准入层；Magpie 是独立镜像中的供应商连接层。`model_policy.py::magpie_client` 使用服务端独立网关凭据，不使用员工模型 Bearer；供应商凭据由服务器 Magpie 私有配置管理。仓库的对接代码不等同于 Magpie 自身源码。

## 原生模型凭据与调用流程

`POST /model/v1/session` 使用桌面员工会话，读取当前目录；只有 `gateway_status=ready` 且存在可用文本模型才发模型凭据。`public_alias()` 对不适合桌面的供应商模型名生成稳定别名，Redis 保存“公开别名 → 实际模型 ID”、策略版本和父会话引用。响应只含工作区、公开模型别名、凭据及期限。

```text
Hermes policy.py::inference_client()
  → POST /model/v1/chat/completions（模型 Bearer）
  → 读取 inference grant 与父会话
  → verified_subject() 复核名册和撤权版本
  → 检查 8 MiB 请求上限、JSON、stream 与公开模型别名
  → 原子续父子凭据
  → admit_call(..., prepare_content=prepare_payload)
  → hermes_chat.forward()
  → Magpie /v1/chat/completions
  → 将响应模型名换回公开别名
```

原生入口每次生成新的 task/call UUID；它不提供客户端幂等键复用语义。用户重发或工具续轮是新的一次准入和计数。

## 当前模型目录不是离线通行证

`employee_model_policy()` 先确认私有部署文件与 Redis 生效摘要一致，再取员工显式／默认授权、当前部门规则和 Redis 当前版本模型授权的交集，最后请求 Magpie `/v1/models` 确认实际目录。缺配置、无交集、目录／策略不可确认分别表现为 `unconfigured`、`no-access`、`unavailable`；测试策略只显示 `test-only`，不能直接签发 ready 模型凭据。

默认员工授权仅在已核实名册后的调用链使用 `enroll_verified_employee()`；它区分首次出现和已撤回授权，不反复补回已用额度。不能仅凭模型在 `/me` 中可见就跳过逐次准入。

## 部门规则与原子预留

`gateway_calls.py::admit_call` 使用名册中的权威部门，不使用请求可选的 `department_id` 提示作为授权依据。顺序为：

1. 加载服务器／隔离测试通道，核对当前目录、模型权限和策略版本。
2. 从该部门 Redis hash 读取 `EffectivePolicy`，核对模型和可选旧客户端脱敏版本。
3. 按精确字面值规则脱敏，长词优先；替换后仍命中则拒绝，不把未确认文本发到上游。
4. 对消息／工具结构进行处理，原生通道调用 `prepare_payload()` 校验历史并脱敏。
5. Lua 同时重查部署摘要、规则快照、员工模型版本、call ID 是否已存在和可用次数；全部通过才增加 `used_calls` 并预留一次。

账本初始状态为 `pending`，`usage_status` 与 `fee_status` 为 `unknown`；记录员工／部门／任务／策略等元数据，不把 `ReservedCall.content` 正文持久化。并发请求共享部门次数，不因客户端填写另一部门而绕过。

`call_limit=null` 表示不设次数上限但仍累计 `used_calls`；数值限制按已用量计算，0 拒绝新调用。次数不是 token 上限、货币预算或固定时间窗口。预留后上游结果不确定时，代码没有自动退款分支；不能按一次用户消息只计一次估算工具会话成本。

## Hermes 历史与工具续轮

`hermes_chat.py::prepare_payload` 接受 user/system/developer/assistant/tool 角色。消息正文为字符串、null 或严格文本 parts；助手可带字符串 `reasoning_content`，以支持 DeepSeek 等模型的推理续轮。工具调用参数按 JSON 解析后脱敏，工具结果沿历史转发，测试核对 call ID 与 tool_call_id 的相关性。

该原生入口接受文本历史与工具协议，不接受任意图像／视频内容。目录里出现模型名不证明企业通道已开放该模型的媒体能力。未知消息字段会在派发前拒绝；允许的顶层采样、流式和工具字段由 `FIELDS` 白名单选择。

## 两条响应路径的完成语义

| 通道 | 转发／解析 | 完成与用量 |
| --- | --- | --- |
| 原生 `/model/v1/chat/completions` | `hermes_chat.forward` | 流式透传 chunk，并在观察到非空 finish_reason 后收到 `[DONE]` 时写 completed；JSON 响应检查 choices 后写 completed。此函数不写 token 对账字段，也不区分 `length` 为独立 incomplete 状态 |
| `/api/workbench/gateway/calls` | `ReservedCall.complete/events` → `magpie_stream.stream_text` | SSE 必须有匹配流 ID、合法结束原因、usage 与 `[DONE]`；`length` 为 incomplete，合法 stop/tool_calls 可 completed；finish 将 token 用量写为 reconciled |

`magpie_stream` 可边到边发文本，聚合分片工具调用，校验工具参数 JSON 与 token 用量，保存的是流 ID 的摘要作为响应关联值。它不表示对完整正文做了摘要存证。流缺失、错误、超时或回执不可信时，返回 `fee-or-result-pending-verification`；Redis 最终写失败也不会冒充已对账。

原生流出现可捕获的上游／协议错误时发 `model_unavailable` 错误事件，资源关闭阶段仍把未确认结果写入待核验状态；HTTP 派发失败可返回 502。两条路径都不能仅因费用未知就宣称“零费用”，也未实现货币计价或供应商账单对账。旧 README 中“没有用量对账”的描述应按这里的通道差异理解。

## 配置发布与运行后果

`gateway_deployment.py` 要求显式 `GATEWAY_ENABLED`、私有绝对路径文件、当前用户或 root 所有且无组／其他权限；测试配置只在 `APP_ENV=test` 下生效。部署文件指定企业、版本、Magpie 地址、网关 key 文件、员工授权和部门规则。

`publish()` 先核验配置和凭据，再用 Lua 原子发布模型授权与规则，记录操作者／版本／摘要；不把网关 key 存进 Redis。相同摘要发布返回 unchanged，不重置次数；同版本换配置拒绝；提高次数上限保留已消耗量。只改私有文件而不发布会导致摘要不一致，目录及调用不可用。

持久 Redis、Magpie 留存设置、反向代理流式行为及供应商连通性均需在目标环境确认，部署步骤见[运行与测试](../operations/run-and-test.md)。FastAPI 准入逻辑本身不替运维证明外部日志／供应商不留正文。

## 测试与未验证范围

- `test_employee_inference.py`：模型凭据绑定桌面、心跳及撤权。
- `test_employee_chat_replay.py`：助手 reasoning、工具相关 ID、未知历史拒绝与不限次数策略。
- `test_gateway_calls.py`：脱敏、实时撤权、权威部门并发次数及不可信回执。
- `test_gateway_stream.py`：首段先于尾段到达，缺结束符／用量或长度截断等终态。
- `test_gateway_deployment.py`：重复发布不补额度、撤回、发布竞态和未发布配置拒绝。

这些是源码中的测试契约，本轮没有运行相应后端套件或请求真实供应商。真实员工完整回复、token 统计与费用结算应分别登记验收。
