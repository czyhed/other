---
type: workflow
title: 员工登录与本机运行时
description: 从 Windows 登录窗追踪浏览器回环、换码、员工档案复核、模型授权、工作区及受管网关启动，解释凭据隔离、心跳和网络路径。
tags: [client, authentication, runtime, lifecycle]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T06:02:18.387Z
sources:
  - id: openwiki-source-573045ebdb6009ccb0012e33
    resource: repo://AGENT.md
  - id: openwiki-source-cec7cb59728b9a3cf75d4c36
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/auth.cjs
  - id: openwiki-source-84bdc953b0e8d836a1efc513
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/model-session.cjs
  - id: openwiki-source-7a4f85a47e00f31f0e715e42
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/owned-gateway.cjs
  - id: openwiki-source-77d0da74a87bd3e13330d4b6
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/session.cjs
  - id: openwiki-source-af51f5fc1e2c843fae9f4108
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/windows-entry.mjs
  - id: openwiki-source-f1d3bf70b37bf12cd7e8fc03
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/windows-request.cjs
  - id: openwiki-source-6d754a05497f1c72689ba461
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/windows.cjs
  - id: openwiki-source-99a57b17c7ea1846e5b7d275
    resource: repo://ajazz/hermes/enterprise-workbench/desktop/workbench.cjs
  - id: openwiki-source-fafd24271b6311af2fdfe992
    resource: repo://ajazz/hermes/enterprise-workbench/runtime/owned_gateway.py
  - id: openwiki-source-a47c1c4e598e6ce61e3eb190
    resource: repo://ajazz/hermes/hermes_cli/workbench/policy.py
generated: { by: "claude-code", at: "2026-12-07T06:02:18.387Z" }
---

# 员工登录与本机运行时

本页源码路径均相对于 `ajazz/hermes/`。企业 API 的权威身份规则见[身份与管理](../server/identity-and-admin.md)，推理授权后的处理见[模型调用](../server/model-gateway.md)。

## 入口与启动顺序

员工版入口是 `enterprise-workbench/desktop/windows-entry.mjs::startDesktop`。它读取安装配置中的企业源地址、取得单实例锁，再建立原生员工会话。Windows 先显示独立登录窗，等待点击；取消登录会关闭会话并退出。

```text
点击登录
  → DesktopSession.start()
  → Workbench.login()
  → browserCode() 创建 127.0.0.1 动态端口与 PKCE/state
  → 独立浏览器访问企业 /api/workbench/auth/authorize
  → 钉钉授权 → 企业 HTTPS /api/workbench/auth/callback
  → 浏览器交回本机 /callback
  → POST /api/workbench/auth/exchange
  → GET /api/workbench/me
  → Workbench.verifiedLaunch() 再读 /me、检查工作区一致
  → POST /model/v1/session
  → prepareEmployee() 与 validation_profile.py 准备工作区
  → startGateway() 等待受管网关 ready
  → 载入 dist/electron-main.mjs 打开 Hermes 原生工作台
```

`browserCode()` 只监听本机 IPv4 回环地址，核对 HTTP 方法、Host、回调路径、唯一 state/code，并只消费一次。等待默认上限为 120 秒，结束时关闭监听器和本次浏览器控制信号。浏览器显示“登录结果已收到”只说明本机收到结果；后续换码、档案、模型授权与网关仍可能失败。

## 两类凭据及降级行为

`Workbench` 在私有字段中持有桌面员工会话，用它读取 `/me`、申请模型凭据、心跳及注销。进入前再次读 `/me`；工作区变化或本地会话已到期会撤销旧会话并要求重新登录。

`model-session.cjs::acquireModel` 对 401/403 直接抛出；其他请求失败返回 `null`。返回的模型会话必须匹配工作区，并满足模型别名、凭据格式及期限约束。缺少有效模型会话时，工作区使用 `enterprise-unavailable` 限制模型；因此界面启动与模型可用应分别核验。

`windows.cjs::prepareEmployee` 构造公开的企业模型策略，并把推理凭据仅放入给网关的启动数据。`owned-gateway.cjs` 在创建子进程前将凭据从环境中取出，通过私有标准输入管道交给监督进程；监督进程再向真实网关交接。`policy.py::capture_workbench_launch` 消费该管道，丢弃旧环境凭据，记录当前进程与启动根目录。桌面员工 Bearer 不属于该模型运行时授权。

运行中的 `workbench_runtime()` 检查进程归属、profile 秘密作用域、企业 URL、模型及凭据一致性。`inference_client()` 还在每次实际请求时重新核对最终 URL 与模型，只允许向配置的聊天端点发 POST；客户端禁用重定向，SDK 自动重试次数设为 0。

## 本机状态与网关所有权

Windows 安装运行时以 `%LOCALAPPDATA%\Enterprise Workbench` 为根，并按服务端返回的工作区 UUID 创建：

| 工作区内路径 | 用途 |
| --- | --- |
| `files/` | 默认文件工作目录 |
| `hermes/profiles/employee/` | employee profile 的本地状态 |
| `desktop/` | 员工桌面用户数据 |
| `user/` | 子进程的用户目录与 AppData |
| `company-skills/<内容摘要>/` | 启动档案携带的说明型技能，分代写入并校验 |

`prepareEmployee()` 拒绝不一致的企业源和工作区，检查目录不是符号链接；技能通过暂存目录写入后重命名，再核对内容。固定工作目录不等于操作系统文件沙箱。

`startGateway()` 等待监督进程输出 `ready`，区分占用、冷启动超时、进程提前退出和错误协议。它保留桌面到监督进程的管道；关闭时发送 EOF，Windows 另设 15 秒退出期限。监督进程核对启动根和 employee profile 的实际网关归属，避免复用另一员工的同名 profile。

## 心跳、失效与关闭

`session.cjs::monitorLease` 默认每 600 秒安排心跳，临近过期会提前；临时故障从 30 秒退避，最长 120 秒。401/403 立即失效，已过墙钟期限的会话不会因迟到响应复活。唤醒时调用 `resume()` 重新检查期限。

`DesktopSession` 在失效或关闭时停止心跳、取消启动、停止网关并注销；释放操作复用同一个 Promise。再次扫码恢复已有窗口时，只接受原工作区身份，避免另一员工接管草稿。服务端续期与撤权细节见[身份与管理](../server/identity-and-admin.md)。

## Windows 的两条网络路径

| 请求 | 实现 | 关键行为 |
| --- | --- | --- |
| 换码、档案、授权、心跳、注销 | `auth.cjs::request` → `windows-request.cjs::windowsFetch` | Windows PowerShell/.NET 查询当前用户系统代理；回环直连；禁止重定向；请求数据走标准输入 |
| 模型推理 | `policy.py::inference_client` | PowerShell 只解析公开目标 URL 的系统代理，再由 Python HTTPX 发请求；`trust_env=False`，同步与异步路径均受约束 |

桌面登录成功不能证明 Python 推理网络已通。排障按“登录按钮 → 浏览器授权 → 本机回调 → 换码 → 两次档案复核 → 模型授权 → 网关 → 首段与完整回复”定位最后成功阶段。

## 测试依据与未确认范围

相关行为测试在 `enterprise-workbench/desktop/test/`：`session.test.cjs` 覆盖心跳、失效、同员工恢复与关闭，`owned-gateway.test.cjs` 覆盖凭据管道及启动错误，`windows-request.test.cjs` 含 Windows 专项。Python 策略测试为 `tests/hermes_cli/test_workbench_policy.py`。执行方法与本轮实际结果见[运行与测试](../operations/run-and-test.md)。

根 `AGENT.md` 记录 RC6 曾在隔离 Windows 11 ARM64 环境运行 x64 成品，验证模拟直连／代理聊天；同时保留真实员工、PAC 和认证代理待验项。该记录不代表本轮已测试成品或生产模型。公司技能目录包的完整发布链也需与启动档案中的旧说明型技能区分，见[技能与工具](../server/company-capabilities.md)。
