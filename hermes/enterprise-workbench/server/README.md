# 企业工作台定制后端

这是独立的 FastAPI + SQLAlchemy + PostgreSQL 服务，不依赖本地验证服务，不挂载 Hermes 配置，也不在桌面安装或执行技能。一个部署、一个数据库只服务于**一个钉钉企业内部应用和一个企业**。登录不创建员工：管理员先核验员工的 `unionId`，加入白名单，员工才能用桌面端登录。每个员工有一个稳定的工作区 UUID。

## 首次部署

1. 在钉钉开放平台创建并发布企业内部应用，核对应用的 Client ID（AppKey）、Client Secret（AppSecret）和企业的 CorpId。开通网页登录，并使目标员工处于应用可用范围内。在权限管理中开通获取用户个人信息（`Contact.User.Read`，供 `/contact/users/me` 使用）；在登录授权中允许获取用户登录时的组织身份（`corpid`）。本服务发起授权时请求 `scope=openid corpid`，不需要 `Contact.User.mobile` 或 `Contact.User.Email`；不要加入未使用的通讯录写权限。`corpid` 是 OAuth scope，与后台 API 权限名称不是一回事。
2. 准备独立 HTTPS 域名和 TLS 反向代理。把**完整且完全一致**的 `https://你的域名/auth/callback` 注册为网页登录回调地址；如平台要求，同时配置相应的安全域名。不要把桌面回环地址注册到钉钉。服务只从 `PUBLIC_ORIGIN` 生成上游回调；不信任请求 Host / Forwarded，更不接受调用方指定的上游 URL。
3. 在本目录运行：

   ```sh
   umask 077
   cp .env.example .env
   # 在本地编辑 .env：填入 HTTPS origin（无路径、无末尾斜线）、应用/企业配置和随机数据库密码
   docker compose up --build -d
   docker compose ps -a
   ```

   首次构建需要经批准的依赖来源；离线机器应先准备审核过的镜像。Compose 等待数据库就绪，再执行幂等的 `init-db`，成功后启动 API。初始化绑定 app ID 和 corp ID，拒绝用其他应用或企业打开同一个库；轮换同一应用的密钥无须换库。数据库端口不对宿主机开放，API 仅监听宿主 `127.0.0.1:8766`。反向代理到这个地址，强制 HTTPS，并仅接收指定域名的流量。
4. **日志是部署边界的一部分。** 默认关闭 Uvicorn access log。代理、WAF、APM、错误追踪、数据库审计和桌面日志均不得记录登录/回调 URL 查询串、Cookie、Authorization、请求/响应正文或 Location；不要启用 HTTP/SQL 调试日志。代理应对 `/auth/start`、`/auth/callback`、`/auth/exchange` 限流，限制请求头/体并设置超时。数据库仅允许运维访问；备份包含员工身份、会话摘要和技能正文，须加密并限制访问。不要提交 `.env`，不要用 `docker compose config` 把真实配置打印到日志。

## 企业模型配置

在服务端 `.env` 配置 `WORKBENCH_MODELS`（单行 JSON 数组，第一项为默认）及 `WORKBENCH_MODEL_API_KEY`。例如：

```dotenv
WORKBENCH_MODELS='[{"alias":"company-chat","url":"https://provider.example.invalid/v1/chat/completions","model":"provider-model-id"}]'
WORKBENCH_MODEL_API_KEY=
```

替换示例地址、模型 ID，在服务器填入密钥。可列出多个模型；不同密钥用条目的 `key_env` 指向单独注入 API 容器的环境变量。改配后重新创建 API 容器。启用新版前用 `docker compose run --rm init` 执行幂等表迁移。未配置模型不影响 `/me`；代理不要缓存 SSE、缓冲响应或记录聊天正文。运维应在代理处限制请求频率。桌面安装包只需要企业 `api_origin`，不需要这份 `.env`。

协议样例见 `contracts/model-v1.json`。`POST /model/v1/session` 只接受桌面登录令牌，`POST /model/v1/chat/completions` 只接受短期推理令牌。两种令牌均不得写入客户端配置；旧版服务无模型接口时不允许个人 provider 顶替。

## 员工和技能管理

先通过企业通讯录或受信的管理员渠道核验**本企业、本应用所对应的** `unionId`。不要采信员工自己提交的邮箱、昵称、手机号、`userId`、`openId` 或截图。`enroll` 不是联网核验工具；它记录管理员核验的结果。正常登录时服务只比较钉钉 API 返回的企业和 `unionId`，不做模糊匹配。例子中的名字和标识均为占位符：

```sh
WS=$(docker compose exec -T api python -m workbench.cli enroll VERIFIED_UNION_ID '员工显示名')
# 重复 enroll 只改显示名，不改变工作区 UUID。
# 将人工审核过的一份文件只读挂入一次性容器；不会挂载整个目录。
docker compose run --rm --no-deps -v "$PWD/reviewed/SKILL.md:/tmp/SKILL.md:ro" \
  api python -m workbench.cli assign "$WS" support /tmp/SKILL.md
docker compose exec -T api python -m workbench.cli revoke "$WS" support
docker compose exec -T api python -m workbench.cli remove-employee VERIFIED_UNION_ID
```

文件必须可由容器内 UID 65532 读取。仅管理员从**受信任目录**导入名为 `SKILL.md` 的常规 UTF-8 文本，≤64 KiB；不接受安装 URL、压缩包、脚本目录或网页上传。slug 最长 64 个 ASCII 小写字母/数字与内部分隔符 `-`，禁止 Windows 保留名。每个工作区最多 32 份。分配会保存全文快照（保留换行）；同名再次分配为替换。正文仍是模型指令，管理员必须审阅其权限意图和引用；“文本”不等于“可信”。

撤销后下次 `/me` 不再返回该技能；不能擦除已经下载的文件或旧会话里的内容。移除员工会级联删除工作区、分配、授权码和全部桌面会话，再次加入会生成新 UUID。`prune` 可定时清理过期临时记录，登录开始时也会清理。过期凭据即使尚未清理也不能使用。`docker compose down` 保留数据卷；不要用 `down -v` 做普通重启。

## 桌面对接契约

1. 桌面先在 **127.0.0.1** 上由 OS 分配空闲端口并监听 `/callback`。生成独立高熵 CSRF `state`（16–256 个 URL 非保留字符）及随机 PKCE verifier（43–128 个 URL 非保留字符），计算 `base64url(SHA256(ASCII(verifier)))`，去掉 `=`。用系统浏览器打开 `GET /auth/start?code_challenge=<S256>&port=<端口>&state=<客户端state>`；不要把 verifier 放到浏览器 URL。仅接受 1024–65535 的端口。
2. 浏览器以独立、不可预测的服务端 state 跳转到 `https://login.dingtalk.com/oauth2/auth`。Secure、HttpOnly、SameSite=Lax、无 Domain 的 `__Host-` cookie 绑定该浏览器。这是顶层浏览器 GET 跳转，不是 iframe。一个浏览器同时只保留最后一次发起的绑定；重复打开时重新开始登录。
3. 钉钉回调 `GET /auth/callback?state=...&code=...` 或 `...&authCode=...`；两个字段冲突则拒绝。服务端向固定的 `POST https://api.dingtalk.com/v1.0/oauth2/userAccessToken` 换取用户 token，要求响应中的 `corpId` 精确匹配配置，再以 `x-acs-dingtalk-access-token` 调固定的 `GET https://api.dingtalk.com/v1.0/contact/users/me` 获取 `unionId`。不跟随上游重定向，不使用请求指定的 host、代理或回调地址，不存储/返回钉钉 token。缺失 `corpId` 时应检查 `corpid` 授权，不能关闭租户校验。
4. 仅成功时，浏览器 302 到 `http://127.0.0.1:{port}/callback?code=<本服务的一次性码>&state=<原客户端state>`。桌面必须核对原始 state、路径及本次监听器后再换码；取消或失败时不回跳，监听器应有超时和取消入口。钉钉授权码绝不作为桌面授权码。
5. `POST /auth/exchange`，`Content-Type: application/json`，请求 `{"code":"…","code_verifier":"…"}`，成功 200 `{"access_token":"…","expires_in":28800}`。登录状态 5 分钟、桌面授权码 60 秒、桌面会话 8 小时，无刷新。消费采用数据库原子操作，重复换码不能产生第二份会话。桌面 token 应保存在操作系统安全存储中。
6. `GET /me`，请求头 `Authorization: Bearer <本服务的token>`，成功 200：

   ```json
   {"workspace_id":"2808eba2-c41c-4f57-bdf4-d46d11b68ebf","display_name":"员工显示名","skills":[{"name":"support","content":"整份 SKILL.md 正文\n"}]}
   ```

   没有分配时 `skills` 为 `[]`。`POST /auth/logout` 使用同一请求头，成功 204，无正文，立即撤销该会话。无效、已注销或过期会话返回 401；身份不在白名单或企业不匹配返回 403；无效登录、PKCE 或重复授权码返回 400；上游接口异常返回 502。

## 离线验证

使用已具备 pytest、FastAPI 和 httpx 的 Python；有 SQLAlchemy 时测试自动通过生产事务适配器访问临时 SQLite，否则通过标准库 SQLite 运行**相同的业务 SQL**（要求 SQLite ≥3.35）。测试不读取 `.env`，钉钉两个上游都是内存 HTTP 模拟。仓库根目录执行（用已安装的解释器替换示例路径，避免测试环境自动安装）：

```sh
HERMES_PYTHON=/absolute/path/to/python scripts/run_tests.sh enterprise-workbench/server/tests/test_backend.py \
  -- -c enterprise-workbench/server/pytest.ini --confcutdir=enterprise-workbench/server
```

`tests/postgres_smoke.sql` 另用于隔离的 PostgreSQL 17：仅在新建、无外部网络、无宿主机数据库挂载的测试容器中，将 `workbench/schema.sql` 复制到容器内 `/tmp/workbench-schema.sql`，用 `psql -f` 执行 smoke 文件。它在临时 schema 中检查授权码消费、防重放、白名单、正文回读和级联注销，最后回滚，不需要真实钉钉账号。该 SQL 检查不等于通过 psycopg 启动了整套 Compose；上线前请在预发布环境另外验证 TLS、真实授权范围、驱动连接及组织可用范围。
