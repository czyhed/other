# 公司 macOS 内测包装配（Apple 芯片）

这一步消费已经构建的产物，不启动登录服务、模型网关或员工应用。只在全新的目录产生候选 `.app`；不会覆盖阶段一安装包。装配成功不是功能验收或签名公证。

1. 从同一待验收源码树重建员工 renderer 和桌面宿主，完成源码比对。安装依赖使用仓库锁文件，构建命令为 `npm run build:workbench-renderer`、`npm run build:desktop-transition`。宿主按实际静态导入打包，并保留独立的两个 sandbox preload；不再复制固定的阶段一文件清单。
2. 从指定源码按 `local-agent/employee-runtime/` 构建全新 `agent-payload`，记录构建输出的清单 SHA-256。**不要在装配时报读入的清单自身为可信摘要**。不要传入开发机的 Python、已有客户端或个人配置。
3. 准备已验收的公司外壳（其 `Contents` 目录）和 Electron 45.5.0 darwin-arm64 的原始 ZIP。装配器只消费指纹匹配的外壳输入，复用图标、启动器、许可证和公开回环 CA，不复制旧宿主、旧 renderer 或旧 runtime。默认保留阶段一回环登录服务；需要连接服务器时，用 `--auth-origin` 将可信 FastAPI HTTPS 源固定到此次候选包的启动器和 bootstrap。

```sh
python3.11 -I deploy/macos/assemble.py \
  --shell-contents "$ACCEPTED_APP/Contents" --electron-zip "$ELECTRON_ZIP" \
  --payload "$SOURCE_BUILD/agent-payload" --payload-sha256 "$BUILD_MANIFEST_SHA256" \
  --output-parent "$NEW_BUILD_PARENT"
```

服务器候选包在以上命令中增加 `--auth-origin https://workbench.example.com`（示例域名需替换为已部署、可信的公司 FastAPI 源；也支持显式端口）。地址必须为纯 HTTPS 源，不得带尾部 `/`、路径、查询串、片段、用户名或密码；域名使用 ASCII/预先转换的 punycode，也支持 IPv4 和方括号 IPv6。地址格式检查不代表服务器已通过连通性或业务验收。

未提供此参数，或显式使用 `https://127.0.0.1:8443`，启动器与 bootstrap 保持已验收文件的原始字节和回环 CA 信任行为。其他源使用系统默认的 Node/Electron TLS 信任，不设置 `NODE_EXTRA_CA_CERTS`，也不加载外壳的回环 CA 安装脚本；不允许跳过证书验证。FastAPI 的浏览器登录与桌面 API 必须使用同一配置源，服务器证书需正常受信任。

服务地址仅在装配时写入候选包，不读取用户配置或调用方的运行时环境变量。启动器保留单 Electron 主进程和单 Dock 入口，使用 `env -i` 清理继承环境，丢弃调用方参数；bootstrap 只接受包内固定的正式模式及源地址。包内不写网关密钥、登录令牌或运行时选择参数。更换源需要重新装配候选包，之后按原流程签名、公证及验收。

外层 `Contents/Resources/agent-payload` 放运行时；相邻的 `desktop/runtime-pin.json` 固定此次构建身份。装配完成前，独立清单验证器会检查**目标副本**的文件内容、额外/缺失项、权限和符号链接。校验和用于绑定构建输入，不能替代公司签名或 macOS 公证。

4. 用临时 HOME、合成登录和隔离工作区验收最终打包的宿主、原版员工窗口和运行时，不调用生产模型。检查 GUI 建会话、换人隔离、关闭及注销、缺件后明确报错；另行验收正式扫码及真实模型调用。没有这些证据，不将临时包当作已签收交付。

包装器回归：`node --test deploy/macos/bundle-host.test.mjs`、`python3.11 -I -B deploy/macos/test_assemble.py`。
