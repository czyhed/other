# 27 · 生产 Magpie 原生 Web

Status: 待人工处理
Category: 功能改进

## Parent
[管理后台规格](../spec.md)

[发布 SOP](../../../SOP/DEPLOY_SOP.md)

**2026-12-14 已上线，待管理员完成浏览器登录复核。** 生产原生 Web 与网关共用原进程和 `/config`。运维界面可能包含写入能力，仅供获准管理人员使用。AJAZZ 双角色只读观测见 [26](26-magpie-masking-observation.md)，部署版只读契约与固定渠道见 [05](05-magpie-read.md)。

## 管理员访问

1. 在这台 Mac 的 OrcaTerm 中打开「端口转发」，启动 `Magpie Web 3430`。已保存本地转发，未选客户端启动时自动启动。两端都限定为 `127.0.0.1:3430`。其他机器须使用获准账号并验证服务器指纹后执行下面的等效命令。
2. 在独立浏览器配置打开 [Magpie Web](http://127.0.0.1:3430/)，看到 `Sign in` 后输入原生 Web 密钥。授权运维从服务器受限文件 `/etc/ajazz-server/magpie-web.env` 按私有凭据流程取得 `MAGPIE_WEB_KEY` 的值。勿将密钥放入 URL、命令参数、工单、截图或聊天。使用独立配置可避免同一主机其他端口收到认证 Cookie。
3. 登录后刷新一次，确认仍可访问管理页。结束时关闭隔离会话并停止隧道。停止转发不会关闭生产网关。

```bash
ssh -N -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes \
  -L 127.0.0.1:3430:127.0.0.1:3430 ubuntu@production.example.invalid
```

## 发布记录

| 项目 | 实测结果 |
| --- | --- |
| 时间和变更范围 | 2026-12-14 00:35:02 CST，配置批次 `20261214-02`。只重建 `ajazz-shared-server-magpie-1`，新容器前缀 `9043604f0c95`。沿用原镜像，无业务源码发版、数据库迁移、账号或防火墙变更。 |
| 运行版本 | `production-host`，`linux/amd64`，Docker `29.6.1`，Compose `5.3.1`，`ajazz-internal-6f86d8e`。镜像 ID `sha256:7ef9c5f7cf77ce765e67d29f8e574b0fd05be5c39c497f57f4ce5151be427859`。 |
| 来源 | 项目 `ajazz-shared-server`，目录 `/opt/ajazz/ajazz-ai-workbench/deploy/server`。原 `.env`、`compose.yaml`，新增受限 Web 环境文件和 `magpie-web-20261214-02.yaml`。发布前后核对服务哈希、变化字段、挂载、网络和镜像。 |
| 数据及恢复 | 数据库修订 `0007_usage_cost`。服务器 `/var/backups/ajazz-magpie-web-20261214-02/` 保存原配置、受限私有备份、服务身份、PostgreSQL 归档、Redis RDB、停写后比对过的 Magpie 状态、覆盖文件、校验清单和 `release.log`。已复核校验清单。 |
| 网关和认证 | `/magpie serve --web=0.0.0.0:3430`，Docker 仅映射宿主 `127.0.0.1:3430`。原 `41000` 健康，原 API 读取模型目录返回 200。服务器匿名访问登录页和受保护接口为 401，正确密钥提交为 303，持会话读取首页为 200。 |
| 外部复核 | 隧道浏览器看到原生登录表单，匿名管理 API 返回 401。停止隧道后本机连接被拒，重启后登录页恢复。Mac 默认虚拟网卡的 TCP 结果不确定，改用物理网卡 `en0` 直连，公网 443 可连接、3430 拒绝连接。服务器无全局 IPv6。 |
| 原服务 | API、边缘、PostgreSQL、Redis 容器身份未变，数据库和 Redis 就绪。公网 `/_edge/ready`、`/admin/`、`/api/admin/auth/me`、空参数回调依次为 204、200、401、400。未执行真实扫码或付费推理。 |

## 后续运维

后续操作此服务要同时指定基础配置和覆盖文件。单独用基础配置重建将关闭 Web。仅运行 `config --quiet` 或 `config --hash magpie`，完整渲染配置会带出密钥。以下命令用于服务器上的只读核对。

```bash
cd /opt/ajazz/ajazz-ai-workbench/deploy/server
sudo docker compose -p ajazz-shared-server --env-file .env \
  --env-file /etc/ajazz-server/magpie-web.env \
  -f compose.yaml -f magpie-web-20261214-02.yaml config --hash magpie
sudo docker inspect --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' ajazz-shared-server-magpie-1
sudo docker port ajazz-shared-server-magpie-1 3430/tcp
sudo docker exec ajazz-shared-server-magpie-1 /magpie healthcheck --addr 127.0.0.1:41000
```

本版本启动时会打印含密钥的登录链接。覆盖文件用 `logging: !override` 将该服务的 Docker 日志驱动改成 `none`，无法通过 `docker logs` 追溯该服务输出。保留容器健康检查和 API 就绪检查。未来恢复日志前先用合成密钥复验输出脱敏。原生 Web 容器内监听所有接口，同桥接网络内仍需原生认证。

## 回滚

获准回滚时先比对原 Compose、环境文件、镜像和受限备份，核对当前运行容器仍对应本批次，确认无进行中请求。停止本机隧道。在原目录只指定原配置，核对原始服务哈希与受限备份 `services.json` 一致，再仅重建 `magpie`。以下切换会短暂停止网关。

```bash
cd /opt/ajazz/ajazz-ai-workbench/deploy/server
sudo docker compose -p ajazz-shared-server --env-file .env -f compose.yaml config --hash magpie
sudo docker compose -p ajazz-shared-server --env-file .env -f compose.yaml \
  up -d --no-deps --no-build --pull never --force-recreate magpie
```

确认原 `/magpie serve`、无宿主 3430 映射、网关 41000 健康、API 模型目录与原公网入口正常。归档覆盖文件并撤回本批 Web 密钥。保留当前 `/config` 和业务状态，数据恢复另按 SOP 处理。

## 验收

- [x] 复核版本、启动参数、Compose 来源、端口空闲、镜像和网关健康。
- [x] 同镜像隔离网络、独立临时 `/config` 和合成密钥演练。匿名、错误密钥均 401，正确密钥 303，HttpOnly、SameSite=Lax，持会话访问页面及合成汇总均 200。验证启动日志、双监听与回滚，演练容器和网络已清理。
- [x] 发布后确认回环绑定、隧道浏览器登录页、隧道停止和重启、公网隔离、生产服务端认证复读、原网关和 API 健康。
- [x] 交付管理员访问、发布记录及实际回滚依据。
- [ ] 获准管理员在 Mac 独立浏览器内用私有密钥登录并刷新管理页。浏览器仅验到登录表单，登录后 200 由服务器端独立验证。仅记录结果。

## Comments

2026-12-13 只读基线为 `serve` 单进程，尚未启用 Web。命令行 SSH 认证此前被拒绝。2026-12-14 通过授权的 OrcaTerm 前台会话完成变更。

`20261214-01` 切换后发现 Compose 服务级 `env_file` 导致配置哈希与运行标签不一致，自动回滚已恢复原单网关并验证健康。七组隔离对照确认差异。原覆盖和失效凭据已移至该批受限恢复目录。`20261214-02` 刷新备份并重新生成密钥，改用第二个 `--env-file` 配合显式变量映射，哈希一致。当前隧道保留启动状态供管理员验收。
