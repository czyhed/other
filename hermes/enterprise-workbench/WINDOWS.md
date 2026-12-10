# Windows 员工版构建与验收

Windows 员工版可交付为面向 Windows 10 22H2 和 Windows 11 x64 的便携 ZIP，或原有的 Windows 11 x64 MSIX。两者都包含原生 v2 员工版、企业授权入口和 Python/Hermes 载荷。FastAPI、PostgreSQL 与供应商密钥留在服务端。本目录的旧 `.tar.gz` 都是源码包，不是安装程序，也不包含本次增量。

## Ubuntu 服务端对接

交付用的 FastAPI 来自 `/Users/apple/Downloads/hj/ajazz-ai-workbench/backend` 当前工作目录。桌面包内的 `api_origin` 指向该服务的 HTTPS 入口。反向代理需要把 `/api/workbench/` 和 `/model/v1/` 转到同一实例，并允许 SSE 增量输出。生产配置使用 `APP_ENV=production`，员工先登记，再扫码。操作员按后端既有部署流程发布部门配额、脱敏规则与员工模型授权，员工在策略状态为 `ready` 时可获取独立的推理凭据。

## 构建

在 Windows x64 开发机使用完整的本工作树以及仓库锁定的 Node/pnpm、Python、Windows SDK 和原生编译环境。不要只取上游 HEAD；`enterprise-workbench`、`scripts/workbench` 和 v2 原工作树修改都要带上。按仓库 Windows 桌面构建说明准备依赖，在仓库根执行：

```powershell
pnpm install --frozen-lockfile
.\enterprise-workbench\build-windows.ps1 -ApiOrigin 'https://workbench.example.invalid' -Publisher 'CN=Example Company'
```

参数填实际企业 HTTPS origin 和企业 MSIX 证书主体；这些是公开配置，不能传入任何密钥。输出查 `apps/desktop/release-employee/AJAZZ-Workbench-*-x64.msix`。普通 `dist:win` 不是员工版。打包脚本不部署服务、安装证书、上传产物或发布商店。生产签名应由自己的签名流程完成；正式分发前必须在目标设备验证签名及信任链。

### Windows ARM64 上组装 x64 版本

在 Windows ARM64 上使用 x64 Node，以及经过验证的 x64 Python、工具和依赖。`prepare-windows-payload.py` 固定了允许复用的上游 MSIX 摘要，并逐项核对依赖锁。用当前工作树生成 `tui`、`web`、`webapp` 三份前端产品后，运行 `python -I enterprise-workbench/prepare-windows-payload.py <官方MSIX> --products <三份产品的父目录>`。脚本将当前员工源码和依赖组装到 `apps/desktop/build/agent-payload`。Windows 构建命令增加 `-UsePreparedX64Payload` 就会执行该解释器并核对员工模块。企业证书的公开主体通过 `-Publisher` 指定。

员工版安装名称为 **AJAZZ AI 工作台**。公司透明原图、多尺寸 ICO 和 Windows 磁贴保存在 `enterprise-workbench/branding/`。本地测试证书签发的包需由测试设备信任其公开 `.cer`。企业分发使用受管设备信任的企业证书，MSIX 清单中的 Publisher 必须匹配该证书主体。

## 便携 ZIP（Windows 10 22H2 / Windows 11 x64）

用已经打包的员工桌面目录（内含 `AJAZZWorkbench.exe`、`resources/app.asar` 和 `resources/enterprise/`）以及同一发行版的 Windows x64 载荷。首次生成的员工载荷在 PM 下载前排除 `llamacpp-cpu`、`llamacpp-cuda`、`llamacpp-hip`、`llamacpp-vulkan`。从既有发行版重封装时，仅去掉四个工具目录和 `tools/facts.json` 中对应的 `packages` 记录。保留 Chromium、Electron 的 Vulkan DLL、Python extras、`enabled-features.json`、`pm/lock.json`、所有启动器及其相对路径。

以下为 `2026.12.3.1` 拆分输入的 PowerShell 示例。在仓库根目录执行，使用 Python 3.13+、7-Zip 和有足够空间的 NTFS 工作盘。`$release` 含 `candidate`、两个清单以及已复制的同版 `agent.7z`。在新的空目录解压载荷，输出 ZIP 指向现有目录中的新文件。

```powershell
$release = 'D:\release\2026.12.3.1'
$work = 'D:\zipwork\r1'
$pins = @{
  'desktop-inputs.json' = 'e2960d42cd9b067c185c368e185aea1f9fdca5fa32d9393214e4de790c7694a6'
  'runtime-inputs.json' = '6235c3ea2bdaf2c5d3a42ce890f69096758331deb9f6e5d3f1be21ed3997ff37'
  'agent.7z' = '5ec776209c67e7f4c3599f48bcf6d41eb5e58cc1add3d7127213ae4b99c4c723'
}
foreach ($name in $pins.Keys) {
  if ((Get-FileHash -LiteralPath (Join-Path $release $name) -Algorithm SHA256).Hash -ne $pins[$name]) { throw "SHA-256 mismatch: $name" }
}
New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
& 7z x (Join-Path $release 'agent.7z') "-o$work"
if ($LASTEXITCODE) { throw 'agent.7z extraction failed' }
python -I scripts/workbench/windows_portable.py --app "$release\candidate" --payload "$work\agent-payload" `
  --desktop-inventory "$release\desktop-inputs.json" --payload-inventory "$release\runtime-inputs.json" `
  --out "$release\AJAZZ-Workbench-2026.12.3.1-Portable-x64.zip"
if ($LASTEXITCODE) { throw 'Portable packaging failed' }
```

对于刚由员工版 electron-builder 生成的完整 `win-unpacked`，命令为 `python -I scripts/workbench/windows_portable.py --app apps/desktop/release-employee/win-unpacked --out AJAZZ-Workbench-Portable-x64.zip`。ZIP 按固定顺序和时间戳写入，使用 ZIP64。重现相同字节时使用相同输入、Python 和 zlib 版本。拆分输入的清单会逐项校验所有保留文件，包括改写前的 `tools/facts.json`。

分别在 Windows 10 22H2 和 Windows 11 x64 上验收。用支持 ZIP64 和长路径的解压工具把整个包解压到较短的本地目录，例如 `C:\AJAZZ`。先退出程序，再移动整个目录并从新的位置启动 `AJAZZWorkbench.exe`。核对扫码登录、企业模型聊天、文件读取及退出后网关生命周期。解释器从 `resources/agent-payload` 解析，员工数据保存在 `%LOCALAPPDATA%\Enterprise Workbench`。升级时退出程序并替换完整目录。该便携包沿用输入发行版的安装戳和桌面二进制。

## RC5 和 RC6 当前用户安装包

Windows 构建机使用 Python 3.11 或更高版本，在仓库根执行 `python -I enterprise-workbench/installer/build.py <冻结的便携ZIP> <输出目录>`。构建程序按已登记的 ZIP 摘要识别 RC5 或 RC6，调用系统 .NET Framework 的 x64 C# 编译器嵌入原包。RC6 输出为 `AJAZZ-Workbench-x64-Lite-RC6-Install.zip`。安装版的下载上限为 500,000,000 字节。

员工退出旧工作台，解压 RC6 ZIP，双击唯一入口 `AJAZZ-Setup-RC6.exe`。安装器以当前用户权限校验并展开到本地固定磁盘的 `%LOCALAPPDATA%\AJAZZ\RC6`，完成后打开工作台。也可从开始菜单的“AJAZZ 工作台 RC6”打开。RC5 和 RC6 分目录安装，员工档案沿用 `%LOCALAPPDATA%\Enterprise Workbench`。解压后的应用内容约 1.2 GB。安装器与工作台各自的进程路径可用于区分共享来源与实际运行位置。此版本供测试使用，尚未进行企业代码签名。

## 从 BotFix 便携包生成联网精简测试包

这是独立的 ZIP 分发路径，不走旧 Setup 或 MSIX 的最低版本检查。Windows 10 的验收目标是 **22H2 x64（build 19045）**；Windows 11 ARM64 上的 x64 模拟运行不能替代原生 Intel/AMD 实测。在两个目标系统都完成测试前，只标注为候选版。员工公开检索用 HTTPS，不依赖 Playwright 浏览器自动化；本范围不宣称 Win10 支持所有可选自动化工具。

基线为 BotFix ZIP（SHA-256 `08fd18650cbbe944abf0298348f4e323d7b7506818328c0fbfcdeef13b1aeacc`）。`scripts/workbench/windows_portable.py --base-zip <BotFix.zip> --overlay <delta.json> --out <fresh.zip>` 按摘要核对基线与变更成员，逐文件回读新 ZIP，拒绝覆盖。`delta.json` 含 `baseSha256` 和以包内路径为键的 `members`；每项有原摘要 `old`、新摘要 `new` 和本机源文件绝对路径 `source`，新增时 `old` 为 `null`。联网策略在桌面包的 `resources/enterprise/validation_profile.py` 和随包 Hermes Python 源码中；不要替换或重签未改动的 EXE/ASAR。根目录的 `TEST-README-zh.txt` 与 `CHECK-WINDOWS.cmd` 分别来自 `checks/portable-test-zh.txt` 与 `checks/check-portable.cmd`。

只省略 `resources/agent-payload/uv-cache/` 的下载种子，不删已安装的解释器、依赖或启动器。冷恢复依赖可能需要联网或从同版原包恢复种子。员工会话只新增公开网页检索，不开放终端；检索词会发送到外部服务，不应提交内部信息。用实际可访问的来源验证日期与内容，并区分网络/额度失败与工具未配置。

## 员工 Lite 版：首次使用可选组件

把校验通过、文件名不变的 WebSlim RC1 完整 ZIP 放在 Lite 工作台目录旁，或由管理员通过 `portable-components/source.txt` 指定同版本组件仓库。允许按需安装时，读取一个声明了 `ffmpeg` 依赖的技能，或在桌面实际提交一段本地语音转写，才会请求相应组件；打开设置或查询可用性不会触发下载。组件写入解压目录，因此该目录必须可写。没有可用来源时应配置来源并重试，不需要提供员工令牌。恢复程序只补文件，并不开放终端、浏览器控制或其他受限工具。

**本地语音另需模型权重。** `python-extras` 恢复的是 faster-whisper 引擎，不包含模型。管理员应将批准的 CTranslate2 Whisper 模型目录配置为 `stt.local.model`（或预置对应版本的本地 Hugging Face 缓存，含分词器文件）。Lite 不会因模型缺失而自动使用账号凭据下载权重，也不会因本地引擎缺失而改走云端上传录音。无法预置权重时，请使用文字输入。

## 验收顺序

1. 运行 `enterprise-workbench/checks/windows-employee.ps1 -Package <包路径>`，记录清单身份、SHA-256、签名状态和随包解释器。结构检查不等于能安装运行。
2. 在没有仓库、Git、系统 Python 或个人模型凭据的 Windows 测试账户安装，从开始菜单打开。取消扫码、使用未登记的测试身份，均不得进入别人的工作区。再用已登记账号登录。
3. 在原生 v2 输入框发送消息，观察企业模型的首段和结束；用已有文件工具读一个随机测试文件并核对答案。核对模型切换、推理档位、原有菜单与产物打开。
4. 退出，确认员工网关停止，再用另一员工登录，核对历史和目录隔离。在独立预发布部署测试上游离线和恢复；不改生产配置做故障注入。
5. 将 Windows 系统版本、包摘要、签名与实际结果记在交付记录。macOS 测试成功不替代上述步骤。
