# 钉钉官方登录与自动进入工作台（macOS）

每次启动时，工作台在全新的 Edge InPrivate 或 Chrome 无痕浏览器配置中打开 `/api/workbench/auth/authorize`。员工扫码后，启动器核对工作区并打开 Hermes Desktop。macOS 支持安装在 `/Applications` 下的 Chrome 或 Edge。

## Windows 员工版

双击 `AJAZZWorkbench.exe` 先显示本地 AJAZZ 登录页。点击“使用钉钉登录”才打开独立浏览器并开始回调等待；直接关闭登录页不会创建登录会话。授权成功后自动进入原员工工作台，无需再次点击“进入”。网络或登录失败会回到登录页，可以重试。

登录页在短期独立进程中显示，不接收 OAuth 令牌。主进程在完成员工验证后才初始化员工桌面的 Chromium 存储和网关。钉钉的认证页面仍由浏览器打开，不在登录页内收集凭据。

Windows 桌面主进程通过系统自带的 Windows PowerShell 5.1 和 .NET 发送企业 API 请求。换码、两次员工身份读取、模型授权、心跳与注销都使用当前 Windows 用户对目标地址的系统代理设置。企业服务直连时按直连访问；本机回环请求直接连接。企业请求保持 TLS 证书校验并禁止自动重定向，授权数据通过子进程的标准输入传递。

从 RC6 起，员工网关创建聊天客户端时，也会用当前 Windows 用户的系统设置为 `/model/v1/chat/completions` 选择直连或代理。系统查询只接收目标 URL。流式应答、TLS 校验和员工模型授权由原 Python 客户端处理。诊断聊天重试时，在工作区的 `logs/errors.log` 中按时间查找 `API call failed` 的首条 `error_type` 和 HTTP 状态。界面的 `Operation interrupted: retrying API call after error` 表示重试等待期间发生了中断。

## 启动

按[构建说明](../README.md)准备好员工版 `apps/desktop`。在完整源码根目录执行以下命令，将配置文件中的 `api_origin` 填为公司的企业服务 HTTPS 地址。示例的 `.invalid` 域名仅作占位，本地开发可填写 `http://127.0.0.1:端口`。

```sh
cp enterprise-workbench/desktop/config.example.json enterprise-workbench/desktop/config.local.json
# 填好 api_origin 后启动
bash enterprise-workbench/desktop/launch-macos.sh "$PWD/enterprise-workbench/desktop/config.local.json"
```

应用密钥和钉钉后台登记的固定 HTTPS 回调由公司服务管理。员工端校验随机回调端口、一次性 state 和 S256 PKCE，在进入前重新请求 `/api/workbench/me` 核对工作区 UUID。桌面会话令牌只在主进程内存中使用。启动器单独取得推理授权，将推理凭据交给本次会话拥有的网关。

## 退出和重试

- 关闭主窗口或按 ⌘Q 会退出整个员工工作台。退出时停止网关，向企业服务请求注销。下次打开时重新扫码。旧的 `native.active` 文件不会触发注销。
- 工作台每 10 分钟发送一次心跳，空闲时仍然续期；服务端成功续期后有效期为 30 分钟。临时网络故障会在到期前重试。
- 电脑唤醒时会重新核对有效期。会话过期或授权被拒绝时，工作台暂停操作并提示重新扫码。使用原员工账号验证成功后即可继续在原窗口编辑和发送当前草稿。
- 断网时，服务端会话可能有效至过期。需要在同一台 Mac 上隔离不同员工的本地文件时，请使用独立 macOS 账号。

## 验证

```sh
node --test enterprise-workbench/desktop/test/*.test.cjs
node enterprise-workbench/checks/login-window.cjs
python3 enterprise-workbench/checks/desktop_api.py
```

跨端检查使用真实 FastAPI、回环回调、临时数据库和本机子进程，模拟上游钉钉身份响应。真实企业验收需要公司已配置的钉钉应用和已登记的员工账号。
