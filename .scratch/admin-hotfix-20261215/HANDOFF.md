# Windows 开发交接

## 接手顺序

1. 在 Windows 的 Orca 打开私有仓库 `czyhed/AI-Wworkbench`。主工作区使用 `enterprise-hermes-final`，拉取最新提交后打开本文件。持续更新 [工单进度表](ajazz-ai-workbench/PROGRESS.md)，需求和验收口径以 [开发规格](ajazz-ai-workbench/DEVELOPMENT_SPEC.md) 和 [GitHub 工单](https://github.com/czyhed/AI-Wworkbench/issues/1) 为准。
2. 先完成 [#2 Windows x64 核心运行包验收](https://github.com/czyhed/AI-Wworkbench/issues/2)。验收分支为 `ticket-2-core`，已核对的候选提交为 `d6abdbe9cd764dce14cd076b642d8fd723052743`。优先用 Windows 上已有的验收目录，复用下载缓存。
3. #2 验收通过后，将修复同步到最新集成点，复核合并结果，再启动 [#3 按需依赖](https://github.com/czyhed/AI-Wworkbench/issues/3) 和 [#4 员工钉钉登录](https://github.com/czyhed/AI-Wworkbench/issues/4)。每张工单按需开 Orca 工作树，最多同时两张，重叠改动串行，只设一个合入执行者。其余依赖见进度表。

## #2 已验证的状态

- 核心 Python 依赖配置和嵌套目录修复已在 `ticket-2-core`。最后一轮本地健康检查零发现，29 项直接相关测试通过。Windows x64 的 core 模式只安装基础依赖，完整依赖仍可显式选择 `all`。
- Windows 11 25H2 x64 验收机已确认有 Git、Python、Node、App Installer 和 SDK 的 `makeappx.exe`、`signtool.exe`。已检出候选提交，pnpm 依赖已安装。最后收到的构建输出为换网后 Electron 44.10.2 下载在 8% 中断，尚无成功的 Windows 冒烟测试、MSIX 文件或安装结果。先看原 PowerShell 的最新输出，再决定从哪一步续跑。
- Windows Orca 的新克隆用于开发。现有验收源码在 `$env:USERPROFILE\h2-4049eaa3\src\hermes`，使用这份目录能复用已下载的依赖。如果这份目录已不存在，可从私库的 `ticket-2-core` 检出同一提交，从新克隆的 `hermes\` 目录运行构建。

## #2 续跑和验收

1. 原 PowerShell 若仍在构建，等它结束。若上次下载失败并已返回提示符，在原验收目录运行以下 PowerShell。源目录须是干净的候选提交。保留 `.cache\`、`.build\` 和 `node_modules\`，续跑无需重新传 ZIP 或加 `--clean`。

   ```powershell
   & {
       $src = Join-Path $env:USERPROFILE 'h2-4049eaa3\src\hermes'
       $sha = 'd6abdbe9cd764dce14cd076b642d8fd723052743'
       if ((git -C $src rev-parse HEAD) -ne $sha) { throw '请核对 #2 验收目录和提交' }
       $saved = @{}
       Push-Location -LiteralPath $src
       try {
           $names = @(Get-ChildItem Env: | Where-Object Name -Match '^(AZURE_|CSC_)' | ForEach-Object Name) + @('HERMES_BUNDLE_ENV_JSON')
           foreach ($name in $names) {
               $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
               [Environment]::SetEnvironmentVariable($name, $null, 'Process')
           }

           python -B scripts\bundles\desktop.py --commit $sha --variant bundled --prepare-only
           if ($LASTEXITCODE -ne 0) { throw '运行包准备失败' }

           $payload = 'apps\desktop\build\agent-payload'
           $inventory = Get-Content -Raw "$payload\runtime-dependencies.json" -ErrorAction Stop | ConvertFrom-Json
           $features = Get-Content -Raw "$payload\enabled-features.json" -ErrorAction Stop | ConvertFrom-Json
           if ($inventory.dependencyProfile -ne 'core' -or $inventory.target -ne 'win32-x64' -or $features.extras.Count -ne 0) {
               throw '运行包不符合 Windows x64 core 配置'
           }
           $inventory | Select-Object dependencyProfile, target, python, sitePackagesBytes

           $inputs = (Get-Content -Raw "${payload}.prepared.json" -ErrorAction Stop | ConvertFrom-Json).inputs
           $tmp = Join-Path $env:TEMP ('hermes-smoke-' + [guid]::NewGuid().ToString('N'))
           $probeDir = (New-Item -ItemType Directory -Path (Join-Path $tmp 'scripts\bundles') -Force -ErrorAction Stop).FullName
           $probe = Join-Path $probeDir 'core_smoke.py'
           Copy-Item scripts\bundles\core_smoke.py $probe -ErrorAction Stop
           $py = $inputs.python
           $entry = Join-Path $inputs.code 'pm\_venv_entry.py'
           & $py -B -I -S $entry $inputs.site_packages $probe --hermes-home (Join-Path $tmp 'home')
           if ($LASTEXITCODE -ne 0) { throw '核心冒烟测试失败' }

           python -B scripts\bundles\desktop.py --prepared .build\desktop-job\prepared.json
           if ($LASTEXITCODE -ne 0) { throw 'MSIX 打包失败' }
           $packages = Get-ChildItem apps\desktop\release -Filter '*.msix' -File
           if (-not $packages) { throw '构建结束，但未找到 MSIX' }
           $packages | Select-Object FullName, Length | Format-List
       } finally {
           foreach ($name in $saved.Keys) {
               [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
           }
           Pop-Location
       }
   }
   ```

2. 记录 `core smoke: PASS`、MSIX 文件名、字节数和 SHA-256。脚本生成的是未签名测试包。使用获准的测试签名流程，核对包发布者、签名及测试机信任状态，再安装并验证 Desktop、Gateway、Agent 正常启动。做一次本地基础工具操作、一次测试模型请求，确认重启后会话仍可打开。证据写入进度表。打包规则见 #2 分支上的 [Desktop 构建说明](https://github.com/czyhed/AI-Wworkbench/blob/ticket-2-core/hermes/apps/desktop/BUILDING.md)。
3. 集成分支在 #2 的原基点后已有文档提交。验收通过后，在 #2 本地工作树同步当前 `enterprise-hermes-final`，核对重放后的 `hermes/` 内容与验收版本是否一致，复测受影响项。确认集成分支是候选提交祖先后再快速前进合入，核对合入提交及证据后更新进度。保留远端 `ticket-2-core` 的原始验收提交供复查。

## 后续开发和交付

- 员工端在本机运行 Hermes Agent、Gateway、会话和工具。企业服务用 FastAPI 负责钉钉身份、模型授权和到 Magpie 的推理转发。保留原生工具能力，较大的可选组件按需安装。
- #4 从旧项目复用员工登录 UI 和 FastAPI 认证。旧源码还在 Mac 的原项目中，Windows 私库克隆不含这部分实现。复用路径查进度表的「旧企业后端复用位置」。开始移植时取得对应源码及核心测试，真实 `.env`、凭据、数据库和生产数据留在原环境。
- 测试期只开放公司批准的模型目录，管理授权界面验收后切到部门策略与员工例外。账户停用、授权撤销与目录外模型在每次新推理请求时均须被拒绝。相关工单使用本地模拟钉钉和 Magpie 验证实际 FastAPI 契约及调用方，真实供应商的内容留存政策在发布前另行核实。
- 改 Hermes 前读 [`hermes/AGENTS.md`](hermes/AGENTS.md) 和对应子目录规则。只跑聚焦自动化测试。Python 测试使用 `scripts/run_tests.sh` 和隔离的 Hermes 数据目录。
- [#10](https://github.com/czyhed/AI-Wworkbench/issues/10) 负责最终企业版 MSIX 和 App Installer 安装、更新及交付，产物以 Windows 构建的 `hermes/apps/desktop/release/` 为准。约 500 MB 是首次下载目标，以实测发布文件大小核对。Git 用于同步源码和锁文件，安装包、依赖目录、缓存及构建输出由 Windows 环境生成。
