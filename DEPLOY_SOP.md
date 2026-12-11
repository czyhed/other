# AJAZZ 部署上线 SOP

> 此公开副本使用占位地址、主机名及 SSH 用户名。实际连接参数通过公司授权渠道获取。

适用范围：AJAZZ 企业 AI 工作台的共享 FastAPI、React 管理后台和生产 HTTPS 入口。生产基线以 **2026-12-11 发布后**的核验为准。早期交接里的 `/admin/` 返回 404，是发布前记录。员工端安装包有独立交付流程，见 [Windows 员工包交接](AGENT.md#windows-原生工具与聊天附件)。

**生产管理后台**：`https://production.example.invalid/admin/`。

**正式发布方式**：统一用 Docker Compose，生产项目名为 `ajazz-shared-server`。Git 仓库根目录的 `deploy/` 是正式构建源码和配套文件、生产 Compose、切换脚本及 `smoke.sh` 的权威位置。业务源码取同一个 Git 发布标签。开发机只保留工作副本，服务器只接收当次部署包；运行所需的私有配置、持久化数据和回滚材料单独保管。

**迁移进度**：12 月 11 日首次上线使用独立 API 容器。现有仓库模板未验证能重建这套运行配置，现有 `backend/Dockerfile` 也未包含管理网页。首次归并到 Compose 前，须把正式构建和切换材料纳入 Git `deploy/`，并在隔离环境走通迁移、切换、冒烟和回滚。当前生产服务尚未在本次文档更新中切换。

## 1. 登录服务器和找文件

**在开发机**，用已验证的 OrcaTerm 会话连接腾讯云东京轻量服务器。生产服务器是 Ubuntu 24.04、`linux/amd64`，主机名 `production-host`，现公网 IP `production.example.invalid`。端口 `22`，SSH 用户 `deploy-user`。旧 IP `previous-production.example.invalid` 只用于识别历史配置。Mac 直连 SSH 已到认证阶段，已验证的运维入口是现有 OrcaTerm 会话。直连可用时按下列命令连接，首次核对主机指纹再接受。OrcaTerm 无法用时，可从腾讯云控制台选中同一台实例，进入「执行命令」。

```bash
ssh -p 22 -o StrictHostKeyChecking=yes deploy-user@production.example.invalid
```

**在生产服务器**，先确认机器和权限。成功标志是返回正确主机名、`x86_64`、Docker 和 Compose 版本，且 `sudo` 验证通过。仓库 Compose 要求 **2.30 或更新版本**，因为它用到 `env_file: format: raw`。

```bash
hostname
uname -m
sudo -v
sudo docker version --format '{{.Server.Version}}'
sudo docker compose version
sudo docker info --format '{{.DockerRootDir}}'
```

| 找什么 | 已核实的位置或查找方式 |
| --- | --- |
| 开发机源码 | 本仓库 `ajazz/ajazz-ai-workbench/`。FastAPI 在 `backend/app/ajazz_workbench/`，迁移在 `backend/migrations/`，管理网页在 `frontend/admin-web/`，构建产物在该前端目录的 `dist/`。 |
| 生产磁盘工程和 Compose | 发布前容器标签定位到 `/opt/ajazz/ajazz-ai-workbench/deploy/server/compose.yaml`，项目 `ajazz-shared-server`。磁盘工程无 `.git`。仓库另有 `deploy/docker-compose.yml`，用于开发环境。 |
| 现网 FastAPI | `ajazz-admin-release-writable`，宿主机 `127.0.0.1:8000`。容器里的源码在 `/app/app/ajazz_workbench/`，迁移在 `/app/migrations/`，Alembic 配置在 `/app/alembic.ini`，管理网页在 `/app/admin-site/`。Python 镜像基于 `python:3.12-slim`。 |
| 保留的 API | `ajazz-admin-release-active` 是同版本、关闭管理模型写入的备用容器。`ajazz-shared-server-api-1` 是切换前留下的旧容器。 |
| 生产 Nginx / TLS | `ajazz-ip-edge` 使用宿主机网络。`/etc/ajazz-tls/edge.conf` 单文件只读挂到容器 `/etc/nginx/nginx.conf`；证书也从 `/etc/ajazz-tls/` 下挂载，子路径用下方命令查。证书定时器是 `ajazz-ip-renew.timer`。 |
| PostgreSQL / Redis | 容器分别为 `ajazz-shared-server-postgres-1`、`ajazz-shared-server-redis-1`，镜像系列 `postgres:16-alpine`、`redis:7-alpine`。Compose 卷键为 `postgres_data`、`redis_data`，容器挂载目标分别为 `/var/lib/postgresql/data`、`/data`。线上卷的实际名称和宿主机路径以下方 `docker inspect` 为准。 |
| Magpie 模型网关 | `ajazz-shared-server-magpie-1`，配置和状态挂在 `/config`。API 从宿主机 `/etc/ajazz-server/` 只读挂载网关策略和访问凭据；实际网关镜像和 Magpie 数据目录用下方命令查。 |
| 现网切换与恢复材料 | 12 月 11 日私有工具在 `/root/ajazz-admin-release-20261211/`，恢复材料在 `/var/backups/ajazz-admin-cutover/`，包含 `state.json`、`postgres.dump`、`edge.original.conf`、`edge.proposed.conf`。这些是当前运行批次的恢复材料。以后服务器只接收当次从 Git 标签生成的部署包。 |
| Docker 存储 | 以 `docker info` 的 `DockerRootDir` 为准。数据卷用 Docker 工具查询和备份。 |

**在生产服务器**执行以下只读命令，记录镜像 ID、状态和挂载路径。成功标志是正在服务的 API 和三个依赖均符合预期，边缘容器运行，且只有这一套 API 占用回环端口 `8000`。命令只取所需字段，避免转储容器环境变量。

```bash
sudo docker ps -a --filter name=ajazz --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
for container in ajazz-admin-release-writable ajazz-ip-edge \
  ajazz-shared-server-postgres-1 ajazz-shared-server-redis-1 ajazz-shared-server-magpie-1; do
  sudo docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}} {{.State.Status}}{{if .State.Health}} {{.State.Health.Status}}{{end}}{{range .Mounts}}{{println}}{{.Type}} {{.Name}} {{.Source}} -> {{.Destination}} rw={{.RW}}{{end}}' "$container"
done
sudo docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' ajazz-shared-server-api-1
sudo ss -ltn '( sport = :8000 or sport = :5432 or sport = :6379 )'
```

## 2. 服务地址和凭据

所有真实密码、密钥、Token、密码校验值放在公司批准的私有凭据位置。需要查路径时使用上面的挂载查询。配置文件名以实际挂载为准，`deploy/server/.env.example` 和 `api.env.example` 可以用来核对字段。日志、发布包和 Git 只记录字段名、状态和路径。

| 服务 | 地址、账号和认证方式 |
| --- | --- |
| SSH / sudo | `production.example.invalid:22`，用户 `deploy-user`。按现有授权使用 `<SSH 私钥>` 或 `<服务器登录密码>`；sudo 按服务器授权。 |
| 管理后台 | `https://production.example.invalid/admin/`。浏览器用 `<管理员账号>`、`<管理员密码>`。API 私有配置使用 `ADMIN_SUPERUSER_USERNAME`、`ADMIN_SUPERUSER_PASSWORD_HASH`，密码校验值用 `<管理员密码校验值>` 表示。`ADMIN_ORIGIN` 是生产 HTTPS 地址，`ADMIN_ENTERPRISE_ID` 与 `DINGTALK_CORP_ID` 一致。 |
| PostgreSQL | Docker 内部 `postgres:5432`，已核实用户 `ajazz`、数据库 `ajazz_workbench`。API 私有配置 `DATABASE_URL=postgresql+asyncpg://ajazz:<数据库密码>@postgres:5432/ajazz_workbench`，特殊字符按 URL 编码。Compose 侧通过 `POSTGRES_PASSWORD_FILE` 挂载独立密码文件，容器路径 `/run/secrets/postgres-credential`。 |
| Redis | Docker 内部 `redis:6379`，模板使用 `redis://:<Redis 密码>@redis:6379/0`。API 用 `REDIS_URL`，Redis 用 `REDIS_CONFIG_FILE` 挂载的 `/run/secrets/redis.conf` 中 `requirepass`。保存会话、模型策略、配额及授权状态。 |
| Magpie | Docker 内部 `http://magpie:41000`。API 通过 `/run/secrets/magpie-gateway-key` 使用 `<Magpie 网关 Token>`；策略文件目标 `/run/secrets/gateway-deployment.json`。供应商 `<模型供应商密钥>` 只在 Magpie 私有配置内管理。批准的镜像引用由 `MAGPIE_IMAGE` 提供，仓库要求固定 `@sha256:` 摘要。 |
| 钉钉 | 官方授权页 `https://login.dingtalk.com/oauth2/auth`，生产回调 `https://production.example.invalid/api/workbench/auth/callback`。API 私有配置字段 `DINGTALK_APP_KEY`、`DINGTALK_APP_SECRET`、`DINGTALK_CORP_ID`、`DINGTALK_CALLBACK_URL`。企业应用凭据用 `<钉钉应用标识>`、`<钉钉应用密钥>`、`<钉钉企业 ID>` 表示。 |
| TLS | 证书和 `<TLS 私钥>` 从 `/etc/ajazz-tls/` 私有挂载。浏览器和冒烟检查均使用正常证书校验。 |

**生产服务器查库**：在已登录的服务器执行下面的只读查询。成功标志是返回 `ajazz`、`ajazz_workbench`、`5432` 和一条当前 Alembic 修订版本，最后单独输出 PostgreSQL 容器的私网地址。查询使用容器内的既有凭据文件，避免把密码放进命令参数。

```bash
sudo docker exec ajazz-shared-server-postgres-1 sh -ec '
  export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"
  psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c "BEGIN READ ONLY; SELECT current_user, current_database(), inet_server_port(); SELECT version_num FROM public.alembic_version; COMMIT;"
'
sudo docker inspect --format '{{range $name, $net := .NetworkSettings.Networks}}{{println $name $net.IPAddress}}{{end}}' ajazz-shared-server-postgres-1
```

**开发机用 DBeaver**：SSH 页填生产 IP、`22`、`deploy-user`，先测 SSH 隧道。主页面填 `docker inspect` 输出的 PostgreSQL 私网 IP、`5432`、`ajazz_workbench`、`ajazz` 和 `<数据库密码>`。成功标志是隧道通过且能执行 `SELECT current_database(), current_user;`。容器 IP 重建后可能变。PostgreSQL 和 Redis 均保留在 Docker 私有网络，生产宿主机的 `127.0.0.1:5432` 没有发布。若 SSH 转发不可用，使用上面的服务器内查询。 [SSH 与数据库排查记录](AJAZZ-服务器部署经验包-2026-12-09/SSH与数据库排查.md)

## 3. 版本号和打包

服务端每次发布用 `YYYYMMDD-NN` 打 Git 标签，同一天从 `01` 开始递增。先在干净的工作副本验证候选提交。确认版号未用过后，在开发机仓库根目录对已验收提交执行 `git tag -a "$release_id" "$release_commit" -m "AJAZZ release $release_id"`，再用 `git rev-parse "$release_id^{commit}"` 核对标签确实指向该提交。这里的 `release_id` 是本次编号，`release_commit` 是已验收提交的完整 SHA。同一版号用于部署包、镜像标签和验收记录。记录提交 SHA、源码清单 SHA-256、归档 SHA-256 和最终镜像 ID。归档传出后如需重打包，使用新编号。

### 3.1 在开发机构建 React 管理网页

从本仓库根目录执行。使用项目 `package-lock.json` 安装依赖。成功标志是构建退出码为 0，`dist/index.html` 存在，资源 URL 以 `/admin/assets/` 开头。

```bash
cd 'ajazz/ajazz-ai-workbench'
npm ci
npm run build --workspace @ajazz/admin-web -- --base=/admin/
test -s frontend/admin-web/dist/index.html
grep -q '/admin/assets/' frontend/admin-web/dist/index.html
```

### 3.2 在开发机组包并核对内容

在开发机从同一个 Git 标签取业务源码和 `deploy/` 中的正式构建材料，再生成部署包。沿用已验证的内层布局时，`backend/` 含 Dockerfile、API 和迁移，`site/` 放本次生成的前端 `dist/` 内容。Dockerfile 将 `site/` 放到 `/app/admin-site`，应用必须注册 `/admin`。12 月 11 日归档可用来比对；把这些能力纳入 Git 后才用新流程出生产包。

下方命令是已验证的候选镜像归档示例。正式 Compose 部署包还须带上同一标签的 `deploy/` 发布文件及其校验清单；以届时提交的正式组包入口为准。在开发机使用空目录存放归档，把 `<已核验构建上下文绝对路径>` 和 `<发布编号>` 替换为本次值。上线包不得包含 `.env`、临时凭据、私钥或备份。成功标志是内外层校验均显示 `OK`，内层含 Dockerfile、迁移、网页入口和静态资源。

```bash
set -e
umask 077
context='<已核验构建上下文绝对路径>'
release_id='<发布编号>'
out=$(mktemp -d "${TMPDIR:-/tmp}/ajazz-package.XXXXXXXX")
out=$(cd "$out" && pwd -P)
test -s "$context/site/index.html"
grep -Fq 'COPY site /app/admin-site' "$context/backend/Dockerfile"
grep -Fq '/app/admin-site' "$context/backend/app/ajazz_workbench/main.py"
cd "$context"
find backend site -type f -print | LC_ALL=C sort | while IFS= read -r file; do
  shasum -a 256 "$file" || exit 1
done > "$out/backend-source.sha256"
shasum -a 256 -c "$out/backend-source.sha256"
tar -czf "$out/ajazz-admin-candidate.tar.gz" backend site
cd "$out"
shasum -a 256 ajazz-admin-candidate.tar.gz backend-source.sha256 > SHA256SUMS
shasum -a 256 -c SHA256SUMS
tar -czf "AJAZZ-admin-$release_id.tar.gz" ajazz-admin-candidate.tar.gz backend-source.sha256 SHA256SUMS
shasum -a 256 "AJAZZ-admin-$release_id.tar.gz" > "AJAZZ-admin-$release_id.tar.gz.sha256"
shasum -a 256 -c "AJAZZ-admin-$release_id.tar.gz.sha256"
```

这个归档只负责交付候选。12 月 11 日归档还带了首次切换脚本，归档 SHA-256 实测为 `6c0703d6df066e97659028b5f3f3976318c745a020e4057104f1654261d517d1`。以后随包发的操作脚本也应纳入校验，凭据单独管理。

### 3.3 在隔离环境演练

- **开发机**：在应用根目录执行 `npm test --workspace @ajazz/admin-web`，成功标志是前端构建和 Electron 测试退出码均为 0。
- **开发机的隔离 Docker 环境**：以同一 Git 标签内 `deploy/` 下的 `smoke.sh` 为正式入口，按该版本脚本的说明运行；首次归并前须提交并验证这个入口。12 月 11 日的临时脚本使用一次性 PostgreSQL、Redis 和测试用 Magpie 模型目录，可用来核对覆盖范围。通过标准是迁移退出码 0、后台 HTML 与静态文件可加载、匿名会话被拒绝、错误来源的登录被拒绝、空参数回调符合预期、管理员登录后能访问名册与模型目录，且 cookie 有 `Secure`、`HttpOnly`。
- **隔离环境的后端**：准备独立测试 PostgreSQL、Redis 和已装测试依赖的 Python 环境，再从 `backend/` 执行 `PYTHONPATH=app python -m pytest -q tests/test_admin_mvp_integration.py`。成功标志是退出码 0，覆盖模拟扫码建档、后台查看、模型分配、重复扫码复用和员工端读取授权。连接串必须指向测试实例。真实扫码另做，见第 5 节。

## 4. 发布上线

1. **在生产服务器做变更前核对。** 执行第 1 节只读命令和第 2 节查库命令，记录当前运行镜像、数据库修订、Nginx 配置哈希和依赖状态。用 `sudo sha256sum /etc/ajazz-tls/edge.conf` 记录配置哈希。确认旧镜像、运行配置、挂载和恢复版本可用。如果本次有迁移，先在隔离环境验证升级后的库仍可被计划中的恢复版本使用。
2. **在生产服务器备份。** 每次用独立受限目录保存 PostgreSQL 归档、Redis 最新状态、Magpie 状态、Nginx、私有配置和上个可用镜像的身份。下面是已核实的 PostgreSQL 逻辑备份方式。成功标志是归档非空、`pg_restore --list` 能看到 `alembic_version` 和员工数据表，`pg_restore --file=/dev/null` 完整读完，且 SHA-256 已记录。Redis 和 Magpie 按获准的停写或一致快照流程保存，投影、授权或配额有变更时一起核对恢复点。12 月 11 日在启用模型写入前保存过 Redis RDB，常规备份和恢复命令待确认。以隔离恢复演练为恢复验收。

   ```bash
   sudo bash -eu <<'BACKUP'
   umask 077
   dir=$(mktemp -d /var/backups/ajazz-release.XXXXXXXX)
   pg=ajazz-shared-server-postgres-1
   docker exec "$pg" sh -ec 'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; exec pg_dump -Fc -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$dir/postgres.dump"
   test -s "$dir/postgres.dump"
   docker exec -i "$pg" pg_restore --list < "$dir/postgres.dump" > "$dir/postgres.toc"
   grep -q 'TABLE public alembic_version' "$dir/postgres.toc"
   grep -q 'TABLE DATA public employees' "$dir/postgres.toc"
   docker exec -i "$pg" pg_restore --file=/dev/null < "$dir/postgres.dump"
   cp /etc/ajazz-tls/edge.conf "$dir/edge.conf"
   (cd "$dir" && sha256sum postgres.dump edge.conf > SHA256SUMS)
   printf 'Verified backup directory: %s\n' "$dir"
   BACKUP
   ```

3. **开发机上传，生产服务器验包。** OrcaTerm 用 SFTP 上传归档和对应 `.sha256` 到同一个私有暂存目录。生产服务器进入该目录，替换编号后执行以下命令。成功标志是外层归档、内层清单及源码都校验成功，构建镜像架构为 `linux/amd64`，输出含镜像 ID。此步骤只构建镜像。

   ```bash
   set -e
   umask 077
   release_id='<发布编号>'
   sha256sum -c "AJAZZ-admin-$release_id.tar.gz.sha256"
   stage=$(mktemp -d ./release.XXXXXXXX)
   tar -xzf "AJAZZ-admin-$release_id.tar.gz" -C "$stage"
   cd "$stage"
   sha256sum -c SHA256SUMS
   mkdir context
   tar -xzf ajazz-admin-candidate.tar.gz -C context
   cd context
   sha256sum -c ../backend-source.sha256
   sudo docker build --platform linux/amd64 -f backend/Dockerfile -t "ajazz-admin-api:$release_id" .
   sudo docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "ajazz-admin-api:$release_id"
   ```

4. **首次归并到 Docker Compose。** 先在隔离环境用该 Git 标签的 `deploy/` 切换脚本演练。核对 Compose 项目名、候选镜像、端口、私有文件、数据库和 Redis 卷均指向预期资源。候选先在独立端口验证就绪、管理静态文件、钉钉回调和管理员会话；演练切换时确认只有一个 API 占用 `127.0.0.1:8000`，旧 API 可恢复，数据库、Redis 和 Magpie 的容器和挂载未被重建。演练通过后在生产发布窗口从当次包执行同一脚本。现有独立容器的接管和失败恢复要由该脚本处理；12 月 11 日的首次上线脚本只适用于历史批次。

5. **Compose 接管后的常规发布。** 在生产服务器进入当次包的正式 Compose 目录，依次预检、迁移、更新 API 并执行第 5 节冒烟。正式 Compose 文件须明确引用本次已经验收的镜像。以下命令也用于首次归并演练中的对应步骤：

   - **预检**：在已核准的生产 `deploy/server/` 目录执行 `sudo python3 -I check_config.py --env-file .env` 和 `sudo docker compose --env-file .env -f compose.yaml config --quiet`。均退出 0。对已由 Compose 管理的基线，再执行 `sudo docker compose --env-file .env -f compose.yaml config --hash api`，和现网 API 的 `com.docker.compose.config-hash` 标签比较。当前独立发布容器以第 1 节读出的运行配置为准。磁盘模板能解析，只表示语法和必填项通过。发布计划还需确认端口、网络、镜像、私有文件和卷与运行基线匹配。
   - **迁移**：在同一目录，确认 Compose `api` 服务引用已验收候选镜像后执行 `sudo docker compose --env-file .env -f compose.yaml run --rm --no-deps --pull never api alembic upgrade head`。成功标志是退出码 0，第 2 节查询的修订值与候选一致。
   - **切 API**：仅在确认运行 API 已由同一 Compose 项目接管、不与独立容器争抢端口时，执行 `sudo docker compose --env-file .env -f compose.yaml up -d --no-deps --no-build --pull never --force-recreate api`。成功标志是新 API 健康、回环就绪、实际镜像为候选，PostgreSQL、Redis、Magpie 的容器身份未变。
   - **Nginx**：现网转发 `/admin/`、`/api/admin/` 和工作台到 `127.0.0.1:8000`，路径按原样转发。若本次边缘配置有改动，按已演练的方法更新挂载并确认容器读到新文件，再执行 `sudo docker exec ajazz-ip-edge nginx -t`。显示 `test is successful` 后执行 `sudo docker exec ajazz-ip-edge nginx -s reload`，成功以公网冒烟为准。单文件 bind mount 用改名替换宿主机文件时，容器可能仍读取旧 inode，重载前应核对容器内外文件哈希。
   - **模型写入**：若有策略、模型授权或 Redis 数据结构变更，先检查当前有效策略、配额与撤销记录、真实模型目录及兼容的写入者。隔离环境验证后再恢复写入。12 月 11 日的 `model-write-gate.py enable` 与那次状态文件和容器 ID 绑定。

## 5. 上线后冒烟与验收

**在生产服务器**：`sudo docker ps --filter name=ajazz` 确认 API 和依赖运行，执行 `curl -fsS http://127.0.0.1:8000/api/v1/health/ready`，应返回 HTTP 200 且 `database`、`redis` 均为 `ok`。该接口没有验证钉钉、上游模型或用量投影。

**在开发机或办公网机器**：执行下面的公网检查。每行按顺序返回 `204`、`200`、`401`、`400`，且 TLS 证书校验通过。空参数回调的 `400` 应来自 API，错误为 `invalid_request`。这一步只验证回调可达。

```bash
base=https://production.example.invalid
for path in /_edge/ready /admin/ /api/admin/auth/me /api/workbench/auth/callback; do
  curl --silent --show-error --max-time 10 --output /dev/null \
    --write-out "%{http_code} $path\n" "$base$path" || break
done
```

**在开发机浏览器**，打开 `/admin/`，用授权管理员账号登录。成功标准：网页 JS 和 CSS 请求返回 200，登录后能打开员工名册、部门、模型管理和用量详情，现有「已核验」档案能显示，退出后刷新需重新登录。管理员会话 cookie 带 `Secure`、`HttpOnly`。模型目录应返回已配置的目录并符合发布计划；功能就绪与用量数据完整分别核对。

**本次现网复测（2026-12-11）**：HTTPS 证书校验通过，依次收到 `204`、`200`、`401`、`400`，后台两项 JS/CSS 资源返回 `200`。Chrome 实测管理员登录、员工名册显示「已核验」、模型管理、用量详情和退出均通过。钉钉授权入口返回 `302`，指向官方授权页并携带生产回调。复测覆盖当前生产批次，Compose 接管需在切换后重跑同一清单。

**在办公网 Windows 机器**，在约定的员工验证时段使用核验过的便携包，先检查 `resources/enterprise/config.json` 的 `api_origin` 是 `https://production.example.invalid`。点击钉钉登录后，API 授权入口应返回 302，由浏览器抵达 `https://login.dingtalk.com/oauth2/auth`，授权请求中的回调应为生产 HTTPS 回调。只记录地址的固定部分和状态。真实扫码目前暂停，下面三项保持待验：

1. 本企业在职、此前未建档的授权测试员工本人扫码，进入工作台首页，管理员能看到一条「已核验」档案。
2. 同一测试员工再扫码，复用原档案和工作区；已有档案的测试账号能进入原工作区。
3. 管理员在部门上限内分配批准的测试模型，保存后回读；员工刷新工作台后能看到该模型并完成约定的测试推理。

发布记录写明时间、版号、镜像 ID、数据库修订、各项通过或待验。员工身份、截图里的业务信息、扫码参数和请求内容留在各自私有系统里。

## 6. 出问题怎么回滚

1. **在生产服务器停止本次切换**。记录问题发生时间、运行镜像、当前数据库修订和边缘健康。确定故障来自 API、Nginx、模型写入还是存储。先保留切换后的最新数据和授权记录。
2. **仅处理 12 月 11 日批次的管理模型写入故障**：如果仍是该批次，且私有脚本、状态文件及它记录的备用容器仍核对一致，在服务器运行 `sudo python3 -I /root/ajazz-admin-release-20261211/model-write-gate.py freeze`。成功标志是输出 `freeze: verified`、只读候选恢复服务、回环和 HTTPS 验证通过。再通过已认证的管理模型接口核对写入开关关闭。这个操作保留现有授权与撤销，仍使用支持现行策略的 API。当前状态下不要运行旧版 `cutover.py rollback`。
3. **新批次 API 回归**：使用该批次演练过的恢复步骤，在生产恢复上一个兼容当前数据库和网关策略的固定镜像及其运行配置。若已正式归并为 Compose 管理，先把服务映射回上一个已验证镜像，再用第 4 节的仅重建 `api` 命令。成功标志是 API 镜像 ID 回到目标，并通过第 5 节。数据库一般保留已验证兼容的迁移。若恢复版本无法正确执行最新模型策略，应暂停受影响的推理入口，直到切回兼容版本。
4. **边缘配置回归**：在生产恢复该批次备份的、与目标 API 匹配的 Nginx 配置，核对挂载后执行 `nginx -t` 和 reload，再测公网后台、回调和边缘就绪。12 月 11 日首次发布留下的 `edge.original.conf` 没有后台路由，只供历史恢复判断。
5. **数据库或 Redis 损坏**：先确认停写范围、可接受的数据损失以及 PostgreSQL、Redis、Magpie 的一致恢复点。在隔离环境恢复并确认员工档案、授权和用量数据。恢复生产前需单独确认，避免覆盖上线后新增记录。发布失败时不要执行 `alembic downgrade`、`docker compose down -v` 或直接用旧 Redis 快照覆盖现网。

## 7. 常见问题

| 现象 | 排查和通过标准 |
| --- | --- |
| SSH `Permission denied` | 已到认证阶段。在开发机确认是否加载了授权私钥，`ssh-add -l` 可查本机 agent。用已验证的 OrcaTerm 会话，或在腾讯云控制台同一实例执行命令。握手阶段断开时先查网络、代理与 TCP 22。 |
| DBeaver 连不上 | 先让 SSH 隧道通过，再核对 Docker 内 PostgreSQL 地址、库名和独立数据库密码。服务器内只读查询成功可帮助区分数据库和隧道问题。 |
| `/admin/` 404 或页面空白 | 查活跃 API 镜像是否带 `/app/admin-site/index.html`，镜像是否注册 `/admin`，`/admin/assets/` 是否返回 200，Nginx 是否仍转发原路径。 |
| 管理接口返回 503 | 会话接口查私有 `ADMIN_` 配置。只有模型目录失败时，查 Magpie 健康、API 的网关密钥挂载及 Redis 生效策略。重发策略前确认不会覆盖现有授权。 |
| 点扫码没出现二维码 | 办公网 Windows 执行 `Test-NetConnection production.example.invalid -Port 443`，查客户端 `api_origin`、TLS、授权请求 302 和钉钉平台的回调登记。旧 IP 的历史包需核对版本。 |
| 公网 TLS 失败或 Nginx 502 | 在生产运行 `systemctl status ajazz-ip-renew.timer`、`sudo docker exec ajazz-ip-edge nginx -t`，再检查 API 回环就绪，确认容器内外配置哈希相同。证书校验、回环和公网探测都通过才算恢复。 |
| SHA-256 对不上或磁盘空间不足 | 停在上传、验包或构建阶段。在生产用 `df -h` 和 `sudo docker system df` 定位空间，重新比对发布包。保留当前镜像、回滚镜像和数据卷。 |

## 8. 待确认

- **首次归并验收**：把正式构建、切换脚本和 `smoke.sh` 纳入仓库根目录 `deploy/`，确认沿用现网依赖与数据卷，在隔离环境验收后安排首次生产切换。
- **登录和凭据保管**：OrcaTerm 当前使用密码还是授权私钥？正式的密码、校验文件及 TLS 私钥由哪个私有位置保管？只需确认方式和位置。
- **生产盘点与恢复**：确认实际 `.env` 路径、Docker 数据根目录、Magpie 完整镜像摘要及持久化宿主机路径、Redis 与 PostgreSQL 的备份周期和保留期。确认生产是否已运行 `usage-projection`、是否已配置生产费率；仓库包含 worker，12 月 11 日浏览器能打开用量页，采集完整性待核实。
- **员工端验收**：确认钉钉开放平台回调登记值、重新开发的员工包版本与 `api_origin`，以及恢复办公网扫码验收的时间。

现有参考文件：[应用目录里的 Compose 模板](ajazz/ajazz-ai-workbench/deploy/server/compose.yaml) · [后端 Dockerfile](ajazz/ajazz-ai-workbench/backend/Dockerfile) · [私有配置和网关手册](ajazz/ajazz-ai-workbench/deploy/server/README.md) · [12 月 11 日首次切换记录](handoff/AJAZZ-生产管理后台发布与回滚.md) · [12 月 11 日发布前盘点](handoff/AJAZZ-生产服务器简表.md)
