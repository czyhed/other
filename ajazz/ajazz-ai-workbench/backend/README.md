# AJAZZ 工作台后端

这里维护管理后台和员工工作台共用的 FastAPI 应用、数据库迁移和后端测试。

**第一次读代码，从[后端架构导览](ARCHITECTURE.md)开始。** 它按业务列出入口，追踪一条员工推理请求，并说明管理包与共享运行时的分工。下面保留源码来源、联调和部署记录。

员工工作台或管理端接入 Skill 提交、审核、分发时，见 [Skill 审核与分发 API](skill-api.md)。

## 唯一维护入口与版本来源

日常后端开发、测试和镜像构建统一使用本目录 `backend/`。2026-12-04 已根据生产 API 容器 `/app` 的全量源码快照完成归并；当次核对的 51 个运行文件逐字节一致。后续正常开发会改变摘要，本文与清单记录的是该次归并基线，不代表未来自动与生产同步。

- 归并记录：[后端源码归并记录](../docs/backend-reconciliation-2026-12-04.md)。
- 逐文件摘要、来源镜像及验证结果：[归并清单](../docs/backend-reconciliation-2026-12-04.json)。
- `.scratch/v2-backend-release/compatibility-candidate/backend/` 是历史发布快照，保留作取证和回溯；不作为日常开发或构建入口。
- 服务器宿主 `/opt/ajazz/ajazz-ai-workbench/backend/` 在核对时落后于实际运行容器。部署前应再次核对来源，不要用宿主旧文件覆盖本目录。

本次带回了线上已有的默认员工模型授权、调用用量对账、工具续轮与流式处理、企业技能及员工公开网页工具接口，并补齐迁移合流。它们的存在不代表客户端工具已开放，也不代表新供应商推理已验收。本次仅整理本地源码，未重新部署生产。

下面保留的登录联调、回环地址与历史 Magpie 验收说明属于开发记录；其中的本机回调与镜像版本不能直接当作当前生产配置。生产凭据、策略和员工数据不随源码归并。

- `app/ajazz_admin` owns the admin HTTP routes, authentication dependencies, request/response contracts, application services and repositories.
- `app/ajazz_workbench` owns the FastAPI entry point, employee routes, shared ORM and runtime, and usage projection. The Python distribution and Docker image install both packages.
- `migrations` contains Alembic configuration and revisions.
- `tests` contains backend tests.
- `requirements.txt` owns runtime Python dependencies.
- `requirements-dev.txt` adds test and Ruff dependencies.
- `pyproject.toml` owns package metadata and tool configuration.

## 本地用量投影演练（#03）

在 `deploy/` 目录使用本机 Docker 和 Compose 2.24.4 或更高版本。每次演练创建独立项目。覆盖文件使用固定合成企业 `audit03-local`、内部网络和项目专属数据卷。需要验收后台登录时，将本次生成的合成管理员密码哈希放在 `AUDIT03_FIXTURE_HASH`；留空时登录关闭。

```sh
project="ajazz-audit03-$(uuidgen | tr '[:upper:]' '[:lower:]')"
local_usage() {
  docker compose --env-file /dev/null -p "$project" -f docker-compose.yml \
    -f compose.usage-local.yaml --profile projection "$@"
}
local_usage build api
local_usage up --no-build --pull never -d --wait
local_usage ps -a
local_usage exec -T usage-projection python -m ajazz_workbench.usage_projection \
  --healthcheck /run/projection/heartbeat
```

核对 API、Redis、PostgreSQL 和一个 `usage-projection` 为 healthy，`migrate` 退出码为 0。探针检查迁移后的两张用量表以及 Redis；每次成功轮询后 worker 刷新心跳，超过 20 秒或依赖不可读时探针失败。`queued` 是 Stream 尚存条数（含 pending），`oldest_ms` 是最老条目从入队至今的毫秒数，空队列为 0。消费组 pending 另查 `XPENDING`。探针只输出数值。

**仅暂停 worker**。持续重试、心跳过期、积压年龄持续上升或事件对账不符时，保存探针、worker 日志、Stream ID 和 pending，再执行 `local_usage stop usage-projection`。核对 API 和两项存储仍就绪、容器 ID 与启动时间一致、已提交调用仍可查、新增事件留在队列。待故障修复后使用 `local_usage up -d --no-deps --no-recreate --wait usage-projection` 恢复现有 worker。按同窗事件 ID 对账成功提交、死信、超期保留和剩余，按企业与调用 ID 对账后台结果、部门及 Token。队列和 pending 均为零才能记为已清空。保留原队列和已提交记录，避免人工重发模型请求。

仅在演练结束并保存证据后，对本次独占项目执行 `local_usage down -v` 清理演练数据。生产部署、AOF、淘汰策略、恢复点及现场对账须另行验收。

## 本地配置与运维结果审计（#05）

启用 `AUDIT_ENABLED` 后，后台保存网关策略、词库或脱敏设置时，用服务端企业、已认证管理员、配置目标和操作 ID 串起尝试与结果。发布网关策略的 `gateway_deployment publish` 也先等 Redis 持久暂存，再将发布结果和策略一并写入 Redis。部署作业的执行身份为 `system`，CLI 的自由文本 actor 标签不会成为平台审计身份。CAS 冲突记失败。连接在不可确定的提交点中断时，查询可能只看到 `attempt`，须核对实际配置后再决定是否重试。

运维入口 `deploy/server/operation_job.py` 运行同一 Compose 项目中预先配置的单次作业。它从 Docker 已退出的容器读服务名、容器 ID、退出时间和退出码，核对项目与作业标签，再通过该项目的 API 容器暂存结果。接收端核对作业企业标签与本机 `DINGTALK_CORP_ID`。退出码 0 记 `success`，其余记 `failure`。作业命令、配置值、stdout、stderr 和备份内容都不进入事件。

在 `deploy/` 目录用专属本机 Docker 项目演练。下例假定已有按当前后端构建的 `${COMPOSE_PROJECT_NAME}-api` 镜像，以及独立测试超管的 `AUDIT05_FIXTURE_HASH`。网络与卷由该项目独占，默认没有宿主端口。

```sh
export COMPOSE_PROJECT_NAME=ajazz-audit05
export COMPOSE_FILE=docker-compose.yml:compose.usage-local.yaml:compose.audit-local.yaml:compose.operations-local.yaml
export COMPOSE_ENV_FILES=/dev/null
export COMPOSE_PROFILES=audit
docker compose up -d --no-build --pull never --wait
python3 server/operation_job.py --run deploy-api
python3 server/operation_job.py --run restart-api
python3 server/operation_job.py --run backup-postgres
python3 server/operation_job.py --run cleanup-postgres
```

`deploy-api` 原子安装一次探针程序，`restart-api` 要求新程序完成重启并更换启动标识；首次发布前重启或重复发布可验证失败结果。`backup-postgres` 用 `pg_dump --schema-only` 导出并校验演练库结构，`cleanup-postgres` 只删除该演练卷中的导出文件。重复备份已有文件、清理不存在的文件均可验证失败。备份校验范围仅为本地结构导出。

保存工具打印的完整 `job` 容器 ID。若投递失败、连接中断或需要核对去重，执行 `python3 server/operation_job.py --replay "$job"`。该命令只重读同一次退出状态并投递，成功暂存会打印 `audit=staged`，进程退出码仍为原作业退出码。若调用方在打印 ID 前失联，从同项目 `docker compose ps -a` 核对原作业，保留容器至读回成功。重新执行 `--run` 会启动独立的新作业。

用该企业超级管理员从「设置 → 审计」或 `/api/admin/audit` 列表及详情核对动作、结果、目标、原退出时间和操作 ID。重投后同一次退出只有一条。确认后按项目清理演练容器与卷。目标环境另需核实作业定义、固定目标、企业标签、镜像版本、Redis AOF 与 worker，并经授权留取目标后台回执。生产发布、NAS 备份恢复和在线数据清理分别验收。

## 桌面端钉钉登录联调

钉钉核验后的员工桌面会话空闲 1800 秒到期。在线桌面每 600 秒用桌面 Bearer 调用 `POST /api/workbench/auth/heartbeat`，JSON 必须包含 `inference_token`。尚未取得模型凭据时传 `null`，只续桌面会话；持有凭据时传入该字符串，一次续期同时覆盖桌面会话与绑定的模型凭据。成功返回 `{"expires_in":1800}`。会话或所传凭据已过期、已撤销、绑定不匹配时返回 HTTP 401，两个有效期都不延长。员工身份和在职状态在每次请求时重新核验。

使用桌面 Bearer 访问员工接口会续桌面会话，签发或使用模型凭据会续父会话和该模型凭据。退出后，此桌面会话签发的所有模型凭据立即失效。员工停用、挂起或已核验的身份解绑时，数据库在同一事务中更新该员工的撤权版本。重新启用或重新核验后必须重新扫码，旧会话、模型凭据及待兑换的登录票据仍然无效。迁移前签发的票据按版本 0 校验，存量会话下次使用时切换到 1800 秒空闲期限。

桌面使用系统浏览器登录。`AJAZZ_AUTH_ORIGIN` 应指向工作台 FastAPI 服务的源地址，而不是钉钉网站：先由本服务创建登录尝试，再重定向到钉钉官方授权页。系统浏览器里是扫码、免密还是二次确认，由钉钉和企业策略决定。

- **后端配置**：在运行 FastAPI 的环境中配置 `DINGTALK_APP_KEY`、`DINGTALK_APP_SECRET`、`DINGTALK_CORP_ID`、`DINGTALK_CALLBACK_URL`。回调必须与钉钉开放平台已发布版本中的完整 HTTPS 地址逐字一致，路径为 `/api/workbench/auth/callback`。它不是桌面为单次登录分配的 `127.0.0.1` 临时端口。
- **本地启动**：在 `backend` 目录运行 `../.venv/bin/uvicorn ajazz_workbench.main:app --app-dir app --host 127.0.0.1 --port 8001 --no-access-log`。真实联调时让 `AJAZZ_AUTH_ORIGIN` 使用回调所在的同一 HTTPS 源（例如反向代理到本机 8001 的测试域名）；授权尝试的安全 Cookie 绑定浏览器访问的主机，不能从 `localhost` 开始再在 `127.0.0.1` 接收回调。API 实例必须使用同一套身份配置与会话存储。若使用 HTTPS 反向代理，确保代理不记录登录查询串和认证头。
- **名册验收**：迁移 `0001_roster_identity` 提供 `departments`、`employees`、`enterprise_identities`。用事先没有工作台档案的本企业内部测试员工扫码，检查员工及钉钉绑定都已落库；再扫一次，员工和工作区 UUID 应不变。管理员可以先预登记员工并指定部门，后台应能查到一条「待扫码核验」记录；预登记本身不是登录授权。员工本人通过钉钉核实后应复用这条档案并显示「已核验」。核验状态与启停状态分开：已停用或挂起的员工，不能靠再次扫码重新开通。仅有钉钉账号、属于其他企业或是外部联系人，都不能据此获得工作台权限。
- **密钥边界**：应用密钥只提供给后端。不要使用 `VITE_` 前缀，不要放入 Electron 配置、示例、截图或提交。需要检查 Compose 语法时可使用 `docker compose -f deploy/docker-compose.yml config --quiet`，避免输出实际环境值。

数据库变更 `0002_identity_verification` 为每条企业身份绑定记录核验时间。旧身份升级后先显示待核验，不推断此前有人扫码；在职状态、绑定和工作区不变。部署前先在独立测试库验证迁移，业务库另行安排升级。

### 真实扫码的本机 HTTPS 验收

平台回调地址已由配置方从 `localhost` 改为 `127.0.0.1`。尚未核对修改后的地址是否已在当前发布版本中生效，也未完成真实员工扫码验收。恢复联调时先比对已发布的完整地址与下方预期值，不要把本机 HTTPS 可用或样式预览当作员工扫码成功。服务端 `DINGTALK_CALLBACK_URL` 的预期值为 `https://127.0.0.1:8443/api/workbench/auth/callback`，客户端 `AJAZZ_AUTH_ORIGIN` 为 `https://127.0.0.1:8443`。两者使用同一主机和端口；从这台 Mac 的系统浏览器发起授权，手机只扫码，不在手机上打开回环地址。

如果已有受本机浏览器信任、SAN 包含 IP 地址 `127.0.0.1` 的证书，可直接让 FastAPI 提供 HTTPS，无需对外提供服务。在 `backend/` 目录、已配置测试企业凭据和测试库并完成迁移的环境中，用已有证书位置启动（不把私钥内容复制到项目）：

```sh
../.venv/bin/uvicorn ajazz_workbench.main:app --app-dir app \
  --host 127.0.0.1 --port 8443 --no-access-log \
  --ssl-certfile "$LOCALHOST_CERT_FILE" --ssl-keyfile "$LOCALHOST_KEY_FILE"
```

先在系统浏览器打开 `https://127.0.0.1:8443/api/v1/health/ready`。只有证书无警告且返回数据库和缓存均就绪时，再从桌面以正式模式扫码；使用开发 CA 的 Node/Electron 也需要信任同一签发者。不要跳过证书验证，不要为测试开放公网隧道。直接在地址栏打开 `/auth/callback` 没有原桌面登录的 state 和 Cookie，不能用于验证扫码。一次验收的顺序是：首次扫码、查看同一员工记录、退出、再次扫码后 UUID 不变、停用后拒绝。记录结果时只留状态码或脱敏业务结果，不记录授权码或令牌。

### 管理后台的人员名册

这是管理普通员工的入口，不是管理员账号注册。后台页面和 `/api/admin/` 须经同一个 HTTPS 源访问。部署者需在服务端设置 `ADMIN_ORIGIN`（无路径）、`ADMIN_ENTERPRISE_ID`（与 `DINGTALK_CORP_ID` 一致）、`ADMIN_SUPERUSER_USERNAME` 和 `ADMIN_SUPERUSER_PASSWORD_HASH`。没有已配置的管理员时不开放名册；员工工作台 Bearer 不能用于管理接口。

如需初始化管理密码，在受信任的本机终端进入 `backend/` 后运行 `PYTHONPATH=app ../.venv/bin/python -m ajazz_admin.provision`。程序交互式读取密码，不要将密码放进命令行。将输出的哈希按 `.env.example` 的指引放入服务端私有配置，不要把密码、哈希或会话材料提交到仓库或贴入聊天。部署配置的独立超级管理员管理本企业人员；普通部门管理员的账号授权和登录不属于这个入口。

验收应区分三步：系统浏览器确实到达钉钉官方域名；实际测试员工授权后回到原登录窗口且显示名册身份；点击「进入工作台」后再次校验身份并打开员工版主窗口。离线测试或模拟确认页不构成这三项的真实联调证据。

### 管理后台指定模型与首次登录默认组

管理后台的模型目录和首次登录默认组可选范围都是网关 `/v1/models` 的完整目录。以下 12 项是指定接入的模型，逐项与网关的精确名称核对：`claude-sonnet-5`、`claude-sonnet-5-5`、`deepseek-v4.1-flash`、`glm-5.3-flash`、`gpt-6.1-sol`、`gpt-6.1-terra`、`gpt-6.2-sol`、`gpt-6-astra`、`gpt-image-2.6-sunburst`、`gpt-image-2.6-flare`、`MiniMax-M4`、`gemini-nano-banana-3`。生产中 `gpt-6.2-sol` 的精确 ID 为 `kkidc-openai/gpt-6.2-sol`。两个 `gpt-image` 模型和 `gemini-nano-banana-3` 的页面名称追加 `-生图`；保存、授权、调用记录始终使用原始完整 ID。

`GET /api/admin/models` 保留完整网关 `items`，另返回 `required_models`，每项含 `name`、`model_id`（未解析时为 null）和 `status`（`available`、`missing`、`ambiguous`）。`required_models` 只用于发布前核对指定模型是否接入，不限制管理员的选择。管理后台「模型管理 → 模型组 → 首次登录默认模型组」从完整目录选择，保存时服务端只拒绝目录外的 ID，明确保存后以独立 GET 确认。读目录和刷新不会修改既有默认组或员工授权；原有员工使用的其他模型仍按完整网关目录计算，历史 ID 不改写。已有默认组含已移出目录的模型时仍回读原值并标注，管理员移除该模型或停用后才能保存。

必要时由部署者用 `ADMIN_REQUIRED_MODELS` 的 JSON 数组指定精确 `provider/model` 绑定，解决同名路由歧义。例如 `["provider-a/deepseek-v4.1-flash"]` 只绑定该模型，不删除其余 11 项。未设置时按十二项各自的精确名称匹配；显式空数组仅供采用通用目录的独立部署，不通过本功能的发布检查。实际发布前以脱敏目录执行离线检查：

```sh
PYTHONPATH=app python -m ajazz_admin.services.model_catalog /path/to/sanitized-models.json
```

输入为 `/v1/models` 的 `data[].id`，无需任何凭据。只有十二项均有唯一匹配且具备精确提供商前缀时退出码为 0，并输出候选 `monitor_public_models`；缺失/歧义退出 1，格式错误退出 2。`--required` 可读取显式绑定的 JSON 数组。此命令只校验提供的快照，不连接网关、不写配置、不发布员工授权，也不能证明供应商推理或生图能力。监控映射还需与实际静态提供商配置核对；若监控需保留历史模型，应与既有映射合并后核验，不能直接覆盖为这十二项。

### 隔离环境的后台管理员

`ADMIN_LOCAL_ACCOUNTS_ENABLED` 默认关闭；仅 `APP_ENV=local/development/test` 且显式设置为 `true` 时使用本地账号库。运行 `alembic upgrade head`，使用专用本地 PostgreSQL、Redis 和同源 HTTPS，初始化现有部署配置超管后再通过后台开通独立的普通管理员。不要在生产或共享账号数据上启用。部署版账号、角色及恢复路径尚待核实；若部署已有账号权威来源，须适配该来源，不开启第二套账号库。本地自动化不是工单 08 的完整验收。

配置超管不会进入可编辑名单；普通管理员不能管理后台账号。后台账号的请求会复核启用状态及授权代次，停用、重置密码或更改钉钉绑定会撤销旧会话，重新启用不会恢复。超级管理员负责通过受控渠道交付初始或重置密码。不要在日志或证据中记录密码、哈希、会话或绑定值。

管理扫码使用独立的 `ADMIN_DINGTALK_APP_KEY`、`ADMIN_DINGTALK_APP_SECRET` 和 `ADMIN_DINGTALK_CALLBACK_URL`，回调必须精确等于 `ADMIN_ORIGIN + /api/admin/auth/dingtalk/callback`，不继承员工应用或员工回调。未确认真实登记时保持为空，start 返回 `503 dingtalk_not_configured`。只能把已经核实的本企业稳定 unionId 绑定到现有普通管理员；不按显示名匹配、不自动建管理员或员工账号。绑定 ID 不进入账号列表。真实管理员扫码与员工扫码均需单独获准验收，本地 mock provider 仅通过测试依赖替换，没有模拟身份登录接口。

`POST /api/admin/auth/dingtalk/start`（同源 Origin）返回 `authorization_url` 和 `expires_in=120`，设置浏览器临时 Cookie；浏览器跳转授权 URL 后，独立 callback 一次性核验并固定跳转 `/admin/?dingtalk=success|denied|expired|unavailable`。前端必须再读 `auth/me`，不可单凭查询参数认为已登录。`POST /api/admin/auth/dingtalk/cancel`（同源 Origin）返回 204，撤销该浏览器待处理的尝试。新扫码、成功密码登录和退出都会替换或取消旧尝试；取消和回调并发时，Redis 原子认领、提交检查确保旧尝试不能签发新会话。扫码开始后的授权变更要求重新扫码。

## IKYQYU 企业模型策略隔离测试

桌面「企业工作台 → 企业模型」菜单在打开时用当前员工会话复核 `GET /api/workbench/me`，展示 `model_policy` 的模型、能力、版本和网关状态。`test-only` 表示隔离测试通道，`ready` 表示已发布的服务器通道就绪；两者均只展示当前获准模型，调用时仍会重新鉴权。`no-access` 表示授权与当前目录没有交集，`unavailable` 表示目录无法确认，`unconfigured` 表示测试策略未启用。

设置 `APP_ENV=test` 和服务端的 `MAGPIE_TEST_POLICY` JSON 可启用测试策略。`origin` 必须是测试方独占的 IPv4 回环 HTTP 服务和动态分配的非特权端口。`gateway_key` 是合成测试网关凭据，`version` 是策略版本，`employee_models` 将已核验的本地员工 UUID 映射到允许的精确模型 ID。更改授权配置时更新版本。员工资料只包含公开策略字段。

`POST /api/workbench/model-test` 使用工作台 Bearer，且请求体仅接受 `model_id`。它重新核验当前员工和 Magpie 的 `GET /v1/models`，以 `POST /v1/chat/completions` 向测试网关提交固定合成内容，只返回测试完成状态、模型 ID 和策略版本。真实提供商、真实钉钉扫码和正式额度、脱敏、计费链路留待后续验收。

在 `backend/` 运行 `../.venv/bin/pytest -q tests/test_auth_local_services.py` 可复现隔离验收。将 `ROSTER_TEST_DATABASE_URL`、`AUTH_TEST_REDIS_URL` 指向独占回环 PostgreSQL 和 Redis 的动态端口，并先将测试数据库迁移至 `head`。测试自行启动动态端口的 Magpie HTTP 契约替身，模拟钉钉身份，使用合成凭据。

### IKYQYW：逐次授权与隔离测试

`POST /api/workbench/gateway/calls` 使用当前工作台 Bearer；请求遵循 `gateway.v1`，额外必填 `model_id`，`model_policy_version` 仍必填并逐次与员工当前版本匹配。新 Agent **不传 `redaction_policy_version`**；后端按名册中的部门逐次读取已生效规则。旧客户端显式传入版本时仅作一致性断言，不匹配则拒绝且不预留。不返回规则正文或当前脱敏版本；实际使用版本只入服务端诊断元数据。请求样例见 `frontend/packages/contracts/fixtures/gateway-text-call.ts`。本轮准入只支持文本。可选的 `department_id` 是不受信任的提示，决策和预留只用当前名册的部门 UUID。每次先验会话与名册，再取实际 Magpie 模型目录并核对服务端授权和版本。`MAGPIE_TEST_POLICY` 仅在 `APP_ENV=test` 时启用。服务器通道需显式设置 `GATEWAY_ENABLED=true`、提供私有部署文件并发布策略；仅修改 `APP_ENV` 不能启用调用。不要用合成测试配置接入付费供应商。

独占测试 Redis（**不用业务 Redis**）由测试方预置以下 hash。前缀 `gateway-test:<企业>` 中的企业取自后端的 `DINGTALK_CORP_ID`，所有 UUID 均使用已核实的测试档案。它们不是客户端输入接口：

- `:employee:<员工 UUID>`：字段为精确模型 ID，值为已生效的模型策略版本；删除字段可立即撤销本通道的派发权限。`/me` 展示的测试目录不是一次调用的通行证。
- `:department:<部门 UUID>`：`available_calls` 为可预留的整数**测试调用次数**；`policy` 是已生效的 JSON 快照，例如 `{"model_ids":["fixture/employee-chat"],"redaction_version":"rules-1","mask_literals":["synthetic-private"]}`。只支持精确字面值脱敏；缺少快照、空规则、含未知规则种类、版本不符或掩码后仍命中，均不派发。仅处理当前请求显式提交的文本。
- `:call:<调用 UUID>`：网关以 Redis 原子操作重新确认授权与规则快照、预留一次并记录员工、权威部门、任务与版本等元数据，不记录输入/输出正文。同一调用不会重复派发；不确定上游是否成功时保留预留，不记零费。管理员应在独占环境安排测试键清理；不要删除正在使用的调用记录或按重试重新初始化计数。

准入测试：沿用上面的临时 PostgreSQL/Redis，运行 `../.venv/bin/pytest -q tests/test_gateway_calls.py`。服务器策略发布见下节。部门策略显式设置 `"call_limit": null` 时只统计成功预留的模型调用次数。数字上限仍按已用次数扣减，`0` 停用调用。一次用户消息可能产生多个工具续轮，每轮单独计数。流式和非流式共用准入判定，不能绕过本通道或将上游凭据交给 Agent。

**网关不留正文是独立的准入条件。** 对 Magpie `6f86d8efffb4`，仅关闭请求归档并不够；默认的 Recent calls 可以展示请求和回复。隔离环境使用 `settings.json` 的 `hideRequestText:true`、`requestArchive:false`、`requestArchiveLocal:false`，不配置同步桶或插件；如启用仅元数据 OTLP，设置 `otel.bodies:false`、`otel.bodiesWhole:false`、`otel.sessions:false`，并核对进程实际收到的 `MAGPIE_OTEL_*` 覆盖值。没有监控需要时关闭整个 OTLP 导出。模型供应商的数据留存独立核验。

放量前及每次镜像或配置更新后，在同一拓扑用两个一次性合成标记验证：在发送和返回方向分别放一个标记并验证双方实际收到；登录运维 UI 查看 **Recent calls 的具体明细**，确认 `hidden:true` 且无法读取正文（只看列表不是证据）；检查对应路由与归档引用、归档目录/桶、日志和实际 OTLP 收集器，两个标记均不得可读，同时应仍能按调用 ID 核对模型、状态和耗时。反向代理、容器日志采集、快照/备份等纳入部署方验收。固定镜像摘要，限制管理入口与存储写权限，以受控配置部署，监测配置/环境漂移；监测失败、配置改变或拓扑未验收时应停止放行。**本分支的 FastAPI 不会替部署方执行生产漂移检测或验证生产日志管线**，未显式启用并发布服务器策略时拒绝派发。服务器环境的日志、留存和供应商配置须由部署方核验。

### 服务器通道：显式配置与持久策略发布

部署模板及操作步骤见 `deploy/server/README.md`。后端设置 `GATEWAY_ENABLED=true` 和 `GATEWAY_DEPLOYMENT_FILE=/run/secrets/gateway-deployment.json`。部署文件包含企业 ID、唯一策略版本、Magpie 源地址、独立网关 Key 文件路径、员工模型授权及部门脱敏/调用次数上限；供应商 URL 和供应商 Key 只交给 Magpie。文件均须为私有绝对路径、普通文件、当前用户或 root 所有，权限为 0600/0400。不要把实际文件提交到源码仓库。

在后端目录或容器内，以服务端配置执行：

```sh
PYTHONPATH=app python -m ajazz_workbench.gateway_deployment publish --actor deployment-operator
```

发布将模型授权和有效规则原子写入 `gateway:<企业>` 的持久 Redis，并记录策略变更元数据。相同配置重复发布不补回额度；提高 `call_limit` 时保留已消耗的次数。已发布版本不得用于不同配置，也不能重新发布旧版本恢复旧授权。修改文件但没有发布、发布文件与当前有效策略不一致时，模型目录显示不可用，调用拒绝。不要删除运行中的额度或调用账本；Redis 必须使用持久卷与 AOF，不能把调用次数上限等同于货币预算。

本轮只支持显式文本请求、精确字面值脱敏和调用次数准入。文本回复收到可信流结束后可完成，费用状态继续为未知；没有实施计价与供应商费用对账。真实服务器、实际模型凭据、模型兼容性和日志留存仍须在目标部署上验收。

本地验证服务器入口可运行 `deploy/acceptance/stream_chain.py --server-mode --wire`，沿用其 `--repo`、`--python`、`--magpie` 参数；加 `--backend-suite` 可先运行完整后端回归。此模式仍使用隔离名册和模拟供应商，只把通道切换为真实服务器配置加载及发布路径。
