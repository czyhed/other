# 阶段二：当前项目集成与验证交接

更新时间：2026-11-30。阶段二已有实现已整合到当前 `ajazz-ai-workbench` 仓库；服务器部署由接手的 agent 执行。本次没有启动云端服务，也没有调用真实模型供应商。

## 代码入口

下列均为本仓库相对路径。部署时使用本仓库的工作目录文件；相关新增文件尚未提交，单纯检出当前 HEAD 不包含全部实现。

| 位置 | 职责 |
| --- | --- |
| `backend/app/ajazz_workbench/api/routes/workbench_auth.py` | 员工认证、资料及 `POST /api/workbench/gateway/calls` |
| `backend/app/ajazz_workbench/gateway_calls.py` | 当前员工与部门授权、脱敏、额度预留、调用幂等及终态 |
| `backend/app/ajazz_workbench/model_policy.py` | 独立 Magpie HTTP 客户端和 `GET /v1/models` |
| `backend/app/ajazz_workbench/magpie_stream.py` | 向 Magpie `POST /v1/chat/completions`，逐段解析回复、usage 和结束回执 |
| `backend/app/ajazz_workbench/gateway_deployment.py` | 私有部署配置加载、策略发布及保留已用额度 |
| `backend/app/ajazz_workbench/effective_gateway_policy.py` | 模型目录与实际准入共用的有效部门规则 |
| `desktop/electron-transition/src/employee-*.ts`、`employee-preload.cts` | 包内 Hermes、员工隔离及受控文本调用 |
| `frontend/workbench-web/hermes/` | 员工工作台原版输入框和回复区接入 |
| `local-agent/employee-runtime/` | 指定源码运行时的构建、完整性校验与受控传输 |
| `deploy/server/` | 独立 FastAPI、Magpie、PostgreSQL/Redis 部署配置 |
| `deploy/acceptance/` | 隔离名册、临时数据服务和模拟供应商的本机验收 |
| `deploy/macos/` | 公司 macOS 包装配与固定 HTTPS 地址 |

Magpie 完整源码是独立项目，不属于本 FastAPI 包；服务器使用经过核验的 Linux Magpie 制品。员工调用路径为：聊天框 → 包内 Hermes/桌面主进程 → FastAPI 逐次准入 → 私网 Magpie → 模型供应商 → 原路返回流。管理后台不参与员工消息转发。

## 整合范围和现有改动

从 `ikyqyz-stream` 开发工作树逐项比较并带入 94 个存在差异或缺失的文件，涵盖后端、契约、测试、桌面、员工 renderer、运行时和部署工具，以及两份阶段验收说明。当前仓库已有管理后台、身份和其他未改动文件保留；未恢复已删除的旧 renderer 或旧架构文档。随后更新本仓库 README、AGENT.md 和服务器说明，避免继续指向阶段零实现状态。

整合时目标分支为 `phase-0/backend-foundation`，HEAD 为 `a4d2d0f643fee98d053f68fe045f0dcd014bbd52`；源工作树 HEAD 为 `02d757c7193b2f8052f4fd3c8d37a005b64230c2`，其尚未提交的实现也已带入。未创建提交或推送。两个 HEAD 都不足以单独重建当前已测试的工作目录。

94 项导入文件的操作和整合后 SHA-256 见 [phase-2-integration-files.json](phase-2-integration-files.json)。

受影响文件的整合前备份及 SHA-256 清单在 `/private/tmp/ajazz-current-integration-5qdr38ii/`（`before/`、`manifest.json`）。该目录属于本次本机操作记录，可能被系统清理，不是运行时依赖。实际采用的代码在本仓库，后续无需从源工作树取文件。未复制个人私有配置、供应商密钥或旧安装包。

## 对当前工作目录执行的检查

这些结果来自整合后的本仓库，不是旧工作树或旧安装包的测试结果。测试使用本仓库 `.venv/bin/python` 与隔离临时 PostgreSQL/Redis；没有连接实际业务库。模型上游为模拟服务，Magpie 为本机真实程序。

| 检查 | 结果和证据 |
| --- | --- |
| 完整后端 pytest | 203 项通过；1 条 Starlette 测试依赖弃用警告；`/private/tmp/ajazz-stream-accept-hrcrhooq/backend-suite.xml` |
| 服务器策略模式 FastAPI → Magpie HTTP/SSE | 通过；一次精确脱敏请求；`streaming → streaming → completed`，注销后 401；同目录 `chain.json`、`wire.json` |
| 桌面与宿主 Node 测试 | 38 项通过；`/private/tmp/ajazz-current-integration-5qdr38ii/desktop-tests.log` |
| 服务器配置预检与实际 Compose 解析 | 6 项通过；另用本机合成配置通过 `check_config.py` 与 `docker compose config --quiet`，未下载或启动服务 |
| macOS 装配单元测试 | 12 项通过 |
| 运行时清单校验单元测试 | 7 项通过 |
| 后端 Ruff 与 `git diff --check` | 通过 |
| 管理后台、员工 renderer、本机 Agent、桌面宿主构建 | 全部成功；日志在上述整合记录目录 |
| renderer 源码和资源核对 | 3884/3884 源文件，9 项登记适配，1055 项构建资源完整 |
| 独立整合检查 | 未发现服务器启动依赖其他开发工作树；指出源码 `electron .` 不含包内运行时，已修正文档，将完整会话验收指向装配后的 `.app` |

renderer 构建使用显式 `HERMES_SOURCE_ROOT` 指向匹配锁文件且已安装依赖的 UI 参考 checkout，只读取其依赖。包内 Python 运行时继续按 `docs/phase-2-source-runtime.md` 使用指定源码；二者用途不同。构建出现已有分包配置弃用、动态导入及耗时提示，未导致构建失败。此次没有重新打出或验收新的完整 `.app`。

复现后端及真实本机 Magpie/模拟上游检查，在仓库根目录执行：

```sh
.venv/bin/python -IB deploy/acceptance/stream_chain.py \
  --repo "$PWD" --python "$PWD/.venv/bin/python" \
  --magpie /absolute/path/to/verified-local-magpie \
  --server-mode --wire --backend-suite
```

此工具只启动自己的临时数据服务，依赖本机已有的 `postgres:16-alpine`、`redis:7-alpine` 镜像。测试模式保持模拟供应商；不得把默认验收脚本改成自动消耗真实模型额度。

## 部署接手边界

- 目标代码根按最新约定是 `/opt/ajazz/ajazz-ai-workbench/backend`，不是旧的 `app`。上传时保留仓库相对结构；具体路径与 Compose 的构建上下文说明见 `deploy/server/README.md`。
- 将本工作目录纳入部署包，排除 `.git`、`.venv`、`node_modules`、缓存、临时验收目录与个人配置。构建运行镜像只需要后端代码和部署材料，员工 renderer 不作为独立网页服务发布。
- `deploy/server/.env.example`、`api.env.example`、策略和 Magpie JSON 只是模板。需核对真实员工/部门映射、独立网关凭据、供应商配置及版本固定的 Linux Magpie 镜像。不能拿样例 UUID 给实际员工授权。
- 先用隔离模拟上游验证目标服务器的健康状态、策略发布、拒绝零派发及流式协议，再安排实际员工与供应商验收。已有本机测试不代表目标服务器或员工登录通过。
- 工作台 HTTPS 入口、证书、钉钉已发布回调和员工包的固定后端地址须一致；本机临时桌面回调继续保留在员工电脑。
- 费用或用量仍可能待核实。部门调用次数限制与供应商货币预算、费用对账分别验收。

接手后先复核本仓库分支、HEAD 和未提交文件，再从 `deploy/server/README.md` 开始核验目标环境；不要只部署旧分支提交或旧工作树的构建产物。

## 原生员工聊天续轮

`POST /model/v1/chat/completions` 在校验员工推理凭据和模型授权后接受助手历史中的字符串 `reasoning_content`，与文本、工具调用参数和结果一并经过部门脱敏，再向模型转发。未知消息字段返回 `400 unsupported_message`，失败的格式校验不消耗次数。员工凭据无效返回 `401 invalid_token`。只有已配置的有限额度耗尽才返回 `429 quota_denied`，部门可通过发布 `call_limit: null` 使用不限次数模式。
