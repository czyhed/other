# Shared private server deployment

This standalone Linux Docker Compose bundle runs the **same FastAPI app** for the employee workbench and administrator backend, a usage projection worker, PostgreSQL, Redis, and Magpie. Run it independently of `../docker-compose.yml`. Only FastAPI publishes a host port, `127.0.0.1:8000` by default, for the existing host HTTPS reverse proxy. The worker, Magpie (`http://magpie:41000`), PostgreSQL and Redis have no published ports. The `private` network is internal; only API and Magpie also join an outbound bridge for DingTalk and the approved provider. Docker network privacy does not impose a destination allowlist: configure that at the server firewall or egress proxy.

**Status: integrated in the current repository; target deployment acceptance remains incomplete.** The target server and private model configuration have been supplied. Three official base images (Python, PostgreSQL and Redis) were downloaded to the target separately; this repository's API and Magpie have not been deployed there. A public HTTPS origin, an immutable Linux Magpie image and effective employee policy still require target-side verification. Templates remain examples, not live credentials. See `../../docs/phase-2-integration.md` for checks performed against this repository.

## Repository layout on the target

The selected target code root is `/opt/ajazz/ajazz-ai-workbench/backend` (renamed from `app`). Preserve repository-relative paths under that root: for example `backend/Dockerfile`, `backend/app/ajazz_workbench/`, and `deploy/server/compose.yaml`. The resulting Python package path is `/opt/ajazz/ajazz-ai-workbench/backend/backend/app/ajazz_workbench/`. The repeated `backend` is the chosen target root plus the existing repository subdirectory. Do not copy only the Python package and expect this Compose build context (`../..`) to resolve. If the deployment agent selects a flattened layout, it must adjust and revalidate both the Compose build context and Dockerfile paths.

Keep private runtime configuration outside the checkout, e.g. `/etc/ajazz-server`; never upload development `.env`, local acceptance profiles or keys with the source bundle. Complete the target-side checks before claiming deployment success.

## Requirements and boundary

- Linux Docker Engine and Compose **2.30 or newer**, Python 3 for the offline checker, an existing host HTTPS reverse proxy, and a dedicated root operated deployment directory. `env_file: format: raw` requires this Compose version.
- Set `MAGPIE_IMAGE` to the **operator supplied full image reference containing `@sha256:` and 64 lowercase hexadecimal digits**. No registry/repository/tag/digest is guessed. Run `check_config.py` before every deployment; Compose's required-variable check alone cannot enforce digest syntax. PostgreSQL and Redis use the same major image families as development; operators may separately lock those tags to reviewed digests before production.
- Confirm the supplied Magpie image has the inspected contract: `/magpie`, UID/GID `65532:65532`, `/config` state and the commands/settings below. A digest proves immutable contents, not source provenance; obtain build provenance/SBOM and architecture from the image supplier. Do not run the local macOS binary in Linux containers.
- The matching backend implements `GATEWAY_ENABLED=true`, `GATEWAY_DEPLOYMENT_FILE` and `ajazz_workbench.gateway_deployment publish`. Deploy that backend revision together with this bundle. Do not mark model access operational until policy publication and the runtime acceptance checks pass.
- Do not patch the backend or `deploy/macos` on the server. Use the matching repository revision. No provider secrets go into desktop code, the API environment, policy JSON, source control, tickets or terminal arguments.

## Private files

Use a dedicated host directory such as `/etc/ajazz-server` with mode `0700`, owned by the deployment operator (commands below assume root). Copy `.env.example` to `.env` alongside `compose.yaml` and set its **absolute host paths**. `.env` contains image/path settings only. Keep the actual files outside the checkout, or under the ignored `.private/` directory for local rehearsal.

| Host file / directory | Consumer and destination | Content |
| --- | --- | --- |
| `api.env` | API and usage projection worker environments | Copy `api.env.example`; actual DB/Redis URLs and registered DingTalk/admin settings. The worker uses the DB and Redis URLs and `DINGTALK_CORP_ID`; it does not mount gateway secrets. |
| `postgres-credential` | PostgreSQL `/run/secrets/postgres-credential` | One random DB credential, matching the API database URL |
| `redis.conf` | Redis `/run/secrets/redis.conf` | Copy `redis.conf.example`; unique random **unquoted hex** credential in `requirepass`, matching API `REDIS_URL` |
| `gateway-deployment.json` | API `/run/secrets/gateway-deployment.json` | Copy the policy example; real enterprise/employee/department assignments |
| `magpie-gateway-key` | API `/run/secrets/magpie-gateway-key` | Separate random printable ASCII gateway token; never the provider key |
| `magpie-config/` | Magpie `/config`, read/write | Private persistent state; never mounted in API |
| `magpie-config/magpie/settings.json` | Magpie settings | Copy `magpie-settings.json.example` |
| `magpie-config/magpie/providers.json` | Magpie providers | Copy `magpie-providers.json.example`; provider URL/model IDs/key only here |

Create the Magpie layout before any Compose command that mounts it. The bind mount uses `create_host_path: false` to avoid silently creating a root owned empty directory:

```sh
install -d -m 0700 /etc/ajazz-server
install -d -m 0700 -o 65532 -g 65532 /etc/ajazz-server/magpie-config
install -d -m 0700 -o 65532 -g 65532 \
  /etc/ajazz-server/magpie-config/home \
  /etc/ajazz-server/magpie-config/cache \
  /etc/ajazz-server/magpie-config/data \
  /etc/ajazz-server/magpie-config/state \
  /etc/ajazz-server/magpie-config/magpie
```

Copy the examples to their private destinations using `install -m 0600` (and `-o 65532 -g 65532` for Magpie JSON files). Create credentials directly in private files with your approved secret manager or a local cryptographic generator; do not paste secrets into shell commands or exported shell variables. Set `api.env`, the gateway token and deployment JSON to `0600`. The PostgreSQL and Redis images run their services as nonroot users: make their two mounted secret files readable in those containers, e.g. `chmod 0444 /etc/ajazz-server/postgres-credential /etc/ajazz-server/redis.conf` while keeping the **host parent directory `0700`**. Other host users cannot traverse that parent. Local Compose file secrets are read only bind mounts; `uid`, `gid`, and `mode` settings do not reliably remap host permissions. Anyone controlling Docker or root can read them.

In `api.env`, use literal values without shell quotes: `format: raw` preserves `$` in an administrator verifier. Percent encode any reserved characters in the DB URL credential, or generate a hex credential. The PostgreSQL database/user are fixed to `ajazz_workbench`/`ajazz` in this bundle. Redis keeps protected mode enabled, authenticates API clients, and persists AOF with `appendfsync everysec`. The health check reads the same Redis config and passes authentication in `REDISCLI_AUTH`, never in argv. Use exactly one unquoted hex token on its `requirepass` line.

The external callback must exactly match the existing public HTTPS registration. Set the administrator origin to that same authorized origin, and keep independent administrator settings empty until an administrator verifier is provisioned. Run the existing backend administrator verifier utility through a private TTY if needed; store its verifier privately, never the plaintext administrator credential.

## Optional administrator accounts

Keep `ADMIN_LOCAL_ACCOUNTS_ENABLED=false` and `ADMIN_ACCOUNT_AUTHORITY_CONFIRMATION` empty until the deployed source of administrator identities, role mapping, and recovery path are verified. If the verified arrangement is one configured recovery superadmin plus ordinary accounts in this application's PostgreSQL `admin_accounts` table, set `ADMIN_ACCOUNT_AUTHORITY_CONFIRMATION=single-superadmin+postgres-v1:<enterprise-id>` in private `api.env`. The enterprise ID must equal both `ADMIN_ENTERPRISE_ID` and `DINGTALK_CORP_ID`. The backend must have applied migration `0008_local_admin_accounts`. Rehearse existing account continuity, role checks, and session revocation before activation. Verify the administrator DingTalk callback registration separately with the authorized administrator. If the deployed authority is different, keep the confirmation blank until that authority is integrated.

## Optional Magpie monitoring reader

The native Magpie aggregate has no enterprise filter. Enable `compose.monitor.yaml` only after confirming the instance processes a single enterprise's traffic and its exact build has been verified against the read-only usage and masking contract. Append this overlay to the deployment's actual base and native Web overlays. It expects Magpie to listen on `magpie:3430` on `private`. The reader adds no host listener. The API and reader containers use the same UID in this bundle. Only those containers mount the dedicated socket volume, and the API mount is read-only. Keep its directory mode `0700` and keep the volume dedicated to this pair. The health check covers socket connectivity. Check actual field availability and scope through the API after activation.

- In private `api.env`, set `MAGPIE_MONITOR_ENTERPRISE_ID` to `DINGTALK_CORP_ID`. The overlay supplies `MAGPIE_MONITOR_SOCKET`.
- In the operator's private Compose variables, set `MAGPIE_DEDICATED_ENTERPRISE_ID` to that same enterprise and `MAGPIE_MONITOR_PUBLIC_MODELS` to the approved JSON provider-to-model allowlist.
- Set `MAGPIE_READER_PROVIDERS_FILE` to the absolute host path of a static mapping containing only the approved provider IDs, their model IDs, `noAutoGroups: true`, and `listOff: true` per provider. Use a root-owned regular file with mode `0600` or `0400`.
- Set `MAGPIE_READER_KEY_FILE` to the absolute path of a root-owned regular `0600` or `0400` file containing the raw Web key. The native Web dotenv file contains a variable assignment and is separate. Mount the raw key in the reader only. Continue using the inference gateway key for inference.
- Run `docker compose ... config --quiet` with the actual file arguments and verify socket mounts, approved images, and enterprise binding in an isolated rehearsal. Within the approved target window compare usage units, true zero versus unavailable, channel mapping, masking records and both administrator roles. To disable this integration through the approved release procedure, omit the reader overlay and recreate the API without the socket setting; the native Magpie Web listener uses its own overlay.

### Optional superadmin masking editor

The private monitoring overlay defaults to read-only. To separately enable the native masking editor after approval, set `MAGPIE_MASKING_MANAGEMENT_ENABLED=true` in the reader's private Compose variables. Only the reader receives that switch. Leave it off for shared instances or until the target build's native `/api/settings` and `/api/settings/redact-rules` save behavior is verified in isolation. Local loopback previews use their dedicated Web listener directly.

The same-origin admin endpoint permits only superadmins to read or save terms, case and word matching, the native secret-masking toggle and prefix/RE2 rules. The terms and toggle save must carry forward the other editable Web preferences. Before enabling, compare a synthetic before/after snapshot of those fields on the exact image. Use a single reader process as the writer. Avoid concurrent changes in Magpie Web or other native clients: Magpie does not provide conditional writes across clients. AJAZZ rechecks a revision, serializes its own edits and rereads after saving. If a save cannot be confirmed, reload and check the effective configuration before trying again. Disabling the editor does not undo previously saved Magpie configuration.

## Configure the supplier without exposing its key

Do this with Magpie stopped, using a secure local editor or your secret manager's file rendering. Disable editor swap/backup/cloud sync and terminal recording for private files. No supplier CLI or remote API call is needed to prepare the files.

1. Edit **only** `/etc/ajazz-server/magpie-config/magpie/providers.json` for the provider. The example is Magpie's actual file format: top level `providers`, each with `id`, `name`, protocol URL field, `key`, `models`, `listOff: true`, and `passErrors: true`. For the enterprise API-key provider, error passthrough returns an upstream failure to FastAPI so the employee can decide whether to retry. `chat` is an OpenAI compatible base ending in `/v1`; `responses` also uses the `/v1` base; `anthropic` uses the provider's root; `gemini` uses its native base (usually `/v1beta`). Choose only the field matching the purchased service and obtain its exact URL from the operator. The example `.invalid` URL and model name are placeholders.
2. Enter the provider key directly into that private JSON `key` field. Keep `0600`, owner `65532:65532`. Keep explicit model IDs and `listOff: true`; this disables automatic supplier model discovery. `noAutoGroups: true` avoids automatic routing groups. Do not use `provider add ... key=...`, `provider key ...`, a shell variable expanded into argv, or a CLI listing that prints provider keys. Never put this key in `api.env` or the deployment JSON.
3. Keep `/config/magpie/settings.json` privacy defaults: `hideRequestText: true`, `requestArchive: false`, **`requestArchiveLocal: false`**, `gatewayConversations: false`, and every `otel` switch false. The actual archive field is `requestArchive`, not `archive`. Compose additionally forces `MAGPIE_OTEL_*` export switches off with empty endpoint/headers. `quotaReads: "asked"` avoids proactive balance polling. Leave S3/WebDAV/GitHub sync and subscription discovery unconfigured. These flags reduce stored content/export; they do not remove the operational metadata Magpie needs for routing/accounting.
4. Generate a **different** gateway token into the private `magpie-gateway-key` file. Provision it into Magpie's persistent state through stdin. After the approved image is locally available, this command is a local configuration action, not a model call (run from this directory):

   ```sh
   docker compose --env-file .env -f compose.yaml run --rm --no-deps -T \
     magpie gateway-key add deployment-api --key - \
     < /etc/ajazz-server/magpie-gateway-key > /dev/null
   ```

   This command starts a one shot container and may pull the image if absent; perform it only during the authorized deployment window. The stdin redirect keeps the token out of argv/history and stdout. Do not run it repeatedly: creation is not an idempotent upsert. Read the nonsecret key ID with `docker compose --env-file .env -f compose.yaml run --rm --no-deps -T magpie gateway-key list` in the private operator terminal and record it privately. The inspected CLI masks gateway tokens in this list; provider listings are a separate command and must not be used to retrieve this ID. Use the recorded ID to restrict its exact `configured-provider/configured-model` IDs, turn administrative access off (`gateway-key admin <id> off`), and disable memory, issuer and MCP access (`gateway-key memory <id> off`, `gateway-key issuer <id> off`, `gateway-key mcp <id> none`). The API needs model inference access, not a Magpie administrative credential.

Magpie will contact the supplier only during authorized runtime use or explicit remote operations; this bundle does not claim that a running gateway is an offline application. Do not run `provider test`, `sync`, `quota`, catalog refresh or real model calls merely to prepare the deployment.

## Deployment policy contract

`gateway-deployment.json.example` describes the agreed backend interface:

- `enterprise_id`: the actual DingTalk enterprise ID, matching API settings.
- `version`: a unique policy deployment version; change it with every policy revision.
- `origin`: exactly `http://magpie:41000` on the private Docker network.
- `gateway_key_file`: exactly `/run/secrets/magpie-gateway-key`, containing only the API's gateway token.
- `employee_models`: backend employee **UUID** to arrays of fully qualified `provider/model` IDs.
- `departments`: backend department **UUID** to `{model_ids, redaction_version, mask_literals, call_limit}`. Use actual roster IDs, approved model IDs, a redaction rule version, private literals to mask, and the approved integer call limit. `call_limit` is a total lifetime call allowance: publication preserves `used_calls`, including when the limit increases. It is not a time window, monetary budget or supplier reconciliation. The sample UUIDs and limit `100` are illustrative and grant no real employee access.

No supplier URL or supplier credential belongs in this file. The `origin` names Magpie, not the model supplier. Do not copy organizational mask literals or employee mappings into public acceptance logs. The backend enforces regular files without symlinks, root or current-UID ownership, and no group/other permissions for both deployment JSON and the gateway key. Keep their host sources `0600` or `0400`; a `0444` mount will be rejected. Local Compose preserves bind-source modes, so do not rely on its default secret mode or unsupported remapping.

The policy publish command is:

```sh
docker compose --env-file .env -f compose.yaml exec -T api \
  python -m ajazz_workbench.gateway_deployment publish --actor deployment-operator
```

`PYTHONPATH=/app/app` is set so module commands resolve inside the existing backend image. The backend validates private files, publishes the effective policy in Redis, and records actor/version/digests without storing the gateway key. Repeating an unchanged publication returns `unchanged` without refilling quotas; changed policy needs a new version. Do not treat a health check or environment variable as evidence that publishing succeeded.

## Audit release gate: local preview and target decision (#11)

**Local green is not production approval.** The standalone and adoption examples below are not the complete audit release inventory. In particular, `compose.adopt.yaml` alone omits the projections. Do not reconstruct a running target from the examples, reuse a previous rollout's authorization, or copy the local fixture adapter, trust database, receiver, prices or account files to a server.

### Reproduce the unified local preview

From the `ajazz/ajazz-ai-workbench` directory of the reviewed checkout, on a local Docker Desktop Unix socket with Compose, Python 3.9+, Node/npm and OpenSSL:

```sh
# Fresh checkout only: use the lockfile and local cache; never download an Electron binary for startup.
npm ci --offline --ignore-scripts --no-audit --no-fund
python3 -I deploy/release_preview.py preview start
python3 -I deploy/release_preview.py preview accounts
```

Start builds the admin assets under `/admin/` and a new project image without network access. The local engine must already have `postgres:16-alpine`, `redis:7-alpine`, `python:3.12-slim` and the dependency donor `ajazz-admin-compose-rehearsal:2a28c9e3c2`; the donor provides installed third-party libraries, **not** the app or the static site. Missing cache/image is a preflight failure. Use the reviewed local dependency inputs or stop, not a live registry or a server configuration. The image records Git revision and a SHA-256 of its staged application inputs. An uncommitted smoke records its base revision plus that content digest, not a claim about a future commit.

`preview` exclusively uses `ajazz-audit11-preview`, **https://127.0.0.1:21443/admin/**. A used port, existing project, image or private state directory blocks a fresh start; never evict it. The developer-only `smoke` mode uses `ajazz-audit11-smoke` and port 21113. Neither mode adopts the prior 20443 preview. Start runs the entire local gate before declaring success. On failure, retain diagnostics and stop the owned instance; a listening port alone is not acceptance.

| Expected local runtime | What must be observed |
|---|---|
| `edge`, `api` | Only the relay publishes `127.0.0.1`; no credentials or storage-network access on the relay. TLS terminates in the API via a Unix socket. Fetch admin HTML **and its built assets** plus the DB/Redis readiness endpoint. |
| `postgres`, `redis`, `migrate` | Separate project volumes, no published ports; migration exits 0, current equals head, no schema drift; Redis AOF `always`, `noeviction`. |
| `usage-projection`, `audit-projection` | One each, same image ID as API, supervised and healthy; recent successful polls, not merely a PID. Validate distinct usage and audit producer/consumer contracts and role-scoped reads. |
| `projection-alerts`, `alert-receiver` | Fresh metrics for both queues, receiver available only on its namespace loopback; new firing **and** resolved receipts when the two workers stop/restart. |
| `backup-postgres` (one-shot `operations` profile) | Run `pg_dump` on the local schema, verify the archive catalog, report its real container exit twice through the deployment job reporter and find exactly one matching `system/backup` outcome as superadmin. |
| Archive command, not an always-running daemon | Fresh project-owned NAS stand-in on `/nas`; real linked business rows copied to a new migrated source DB, age only the copy, pin the manifest/batch and read both tables from another migrated DB. Never clean online preview rows. |

`accounts` prints usernames, roles and paths only. Read the individual generated credential using a private local viewer, not a shared terminal/log. `super.txt` and `admin.txt` are mode 0600 inside the instance directory (0700). The ordinary account is created via the normal superadmin endpoint. Confirm the loopback certificate with `openssl x509 -in "$HOME/.local/state/ajazz-audit11-preview/server.pem" -noout -fingerprint -sha256` before accepting a browser exception **for this local preview only**; no system trust changes. Do not send the key, cookies, passwords or fixture callback parameters to anyone.

1. Sign in as `release-super`; open **设置 → 平台审计** (`/admin/#/settings/audit`). Match fresh request IDs from the business receipts to `auth/login`, `system/admin_gateway_test`, the Skill actions and `model/model_call`. Open a model row and its linked AI call. Login, governance, upload/inspection/publication, download, withdrawal and employee inference go through the real application routes. Only the external directory and inference response are local fixtures; no fabricated audit table inserts. An additional contract-only DB tests duplicate and incompatible wire samples, **not** business coverage.
2. Sign out; sign in as `release-admin`. Confirm audit settings/details are denied but **调用日志** is accessible. Find the two call IDs in the receipts. Both have 5 input + 3 output tokens in the call-time department. `fixture/release-chat` has USD 0.000022 at `release-v1`; `fixture/release-unpriced` has no version or amount (not zero). The rate gate compares the previous price-only file with the candidate, retaining v1 and adding a future v2. Do not use these prices for actual billing.
3. Rehearse as needed, with no concurrent operator actions during the archive sample. `gate` generates **new** marked samples, not a second preview; `alerts` briefly stops only the two owned workers and `archive` never uses `--cleanup`. By default receipts remain in timestamped `~/.local/state/ajazz-audit11-preview-receipts/` directories, outside the disposable instance. Use `--evidence /private/path` to select another private parent. `inventory.json`, `backup-job.json`, `business/*.jsonl`, `business-chain.json`, `contracts.json`, `alerts-*/`, `archive-*/`, `final-inventory.json` and `result.json` distinguish observed stages. A failed or partial run is not a publish receipt; retain its console log too. **Pre-review, approval, rejection and feedback have no business entry.** Record them separately as open; upload, scan, publish, withdraw and download are the five implemented operations, not evidence of all nine.

```sh
python3 -I deploy/release_preview.py preview status
python3 -I deploy/release_preview.py preview gate       # business + compatibility + alerts + restore
python3 -I deploy/release_preview.py preview archive    # independent new isolated recovery sample
python3 -I deploy/release_preview.py preview stop       # removes only this owned disposable project/data, image and credentials
```

### Publish / hold on the actual target

Record for **each** row: UTC start/end, environment and tenant scope, checkout and immutable running image IDs, inputs/window, expected and observed counts or outcomes, sanitized receipt location, and owner of any outstanding condition. No completion inferred from a tracker state. Missing or contradictory evidence means **HOLD**. Do not archive configuration dumps, cookies, raw Streams, employee content, Skill bytes or secrets as evidence.

1. **Read-only inventory first, separate write approval later.** Identify active Compose projects/files/profiles and externally managed dependencies. Compare `config --services` with `ps -a` and narrow `docker inspect --format` output for every container: image ID, instance count, restart policy, health, networks/ports, logging and volume identity. Include edge, API + exact static bundle, real Magpie and dedicated reader if enabled, PG/Redis, both independent workers, monitor/notification path and archive timer/job. Resolve ownership and missing services before rolling anything out. Never print full `config`/`inspect` on target. Inventory migrations, Redis AOF/fsync/noeviction, free disk, backup consistency and a tested recovery point before enabling consumption.
2. **Compatibility, retention and prices before writers.** Rehearse released producer bytes against each candidate worker on migrated isolated storage: legacy/v1/v2 usage, v1 audit, null legacy request IDs, duplicate delivery, unsupported formats quarantined by source ID; check commits before acknowledgements, reclaim, retention holds and DLQ failure preserving input. Run `python -m ajazz_workbench.usage_price_check --previous PREVIOUS.json CANDIDATE.json` on price-only inputs. Use `--initialize` only for a confirmed first rollout, never to replace missing history. Require user-approved USD versions/effective times and immutable prior rates; run worker-compatible migrations before enabling a new producer. No automatic 30-day purge or retroactive repricing.
3. **Production replay and end-to-end evidence.** Within an authorized window capture initial Stream length, oldest ID/age, pending/group offsets, new IDs, committed unique receipts, duplicate and quarantine IDs, retained/out-of-window IDs and ending pending/remaining. Reconcile events and calls separately; pending is a subset of remaining, not another disposition. The historical 1,971 was a snapshot, not an acceptance count. Verify the call ID, request ID, department, status, tokens and price or unpriced result through the normal authorized admin read. No repeated inference to manufacture history. Compare Magpie only for the attested same tenant, mapped model and identical cutoff (not `read_at`); keep its aggregate separate. Missing cutoff/mapping means not comparable.
4. **Four categories plus adverse outcomes.** Require fresh normal business/ops records, including a real authorized deployment/backup outcome, not manual inserts or a startup health page. Test superadmin-only audit and query trails, ordinary admin calls, model linkage, privacy/tenant isolation; check high-impact writes pause when audit cannot durably stage while an employee call still follows its existing admission policy. Protect existing access and quotas. Four samples do not replace action-specific coverage; keep the four Skill gaps above open.
5. **Monitoring and recovery on target.** Verify fresh heartbeat, depth, pending, lag, oldest age, gaps, repeated writes, dead letters and notification backlog for **each** worker; agree actual thresholds, then confirm actual Tencent delivery **and recovery to the intended recipient**. Verify authorized NAS connectivity/capacity/access, monthly manifest with row counts/checksums and independent receipt, isolated restore and same-tenant request links/legacy nulls. Demonstrate unavailable/corrupt destination retains online rows; see [monthly archive procedure](monthly-archive.md). No deletion before verification and explicit authorization. Local receiver/volume are not substitutes for either target receipt.
6. **Hold or roll back.** Missing images, migration drift, no verified recovery point, unavailable notification/NAS, unapproved prices or any need to handle real DingTalk/Magpie secrets: stop and report. Do not start replay, rotate credentials, clear streams, enable cleanup or publish. When authorized, pause a faulty worker, retain pending/committed data and DLQ, preserve consistent backups, and review producer/consumer/schema compatibility before rollback. Never run a local preview teardown against the target.

## Offline checks and operator startup

From this directory, first run:

```sh
python3 -I test_check_config.py
python3 -I check_config.py --env-file .env
docker compose --env-file .env -f compose.yaml config --quiet
```

The checker renders Compose locally and verifies the image digest and host exposure; it does not validate private JSON schemas, inspect image contents, connect to the Docker daemon, start containers, or query a registry. The final quiet config check also resolves the API env file without printing its contents. Avoid plain `docker compose config` or `config --environment` on production secrets: output may include API credentials. Never use `--resolve-image-digests`/`--lock-image-digests` for an offline check.

Only after the private values, supplied image/provenance, backend gateway implementation, backup destination and HTTPS proxy are ready, an operator can perform deployment:

1. Pull the approved service images and build the API and worker with the **existing** `backend/Dockerfile`. `docker compose --env-file .env -f compose.yaml pull magpie postgres redis` and `docker compose --env-file .env -f compose.yaml build api usage-projection` perform external downloads; they were not run in preparing this bundle.
2. Provision the Magpie gateway token as above. Start dependencies with `docker compose --env-file .env -f compose.yaml up -d postgres redis magpie`.
3. Migrate the shared database: `docker compose --env-file .env -f compose.yaml run --rm --no-deps api alembic upgrade head`. Back up an existing DB first. This is a schema operation; inspect the migration plan for upgrades.
4. Start API and the reporting worker: `docker compose --env-file .env -f compose.yaml up -d api usage-projection`. Check `docker compose --env-file .env -f compose.yaml ps` and loopback `/api/v1/health/ready`. This readiness route checks DB/Redis, not supplier health, policy publication, or projection completeness.
5. Run the policy publish command with the matching backend revision. Keep its sanitized receipt, policy version and image digest in the private operational record.
6. Configure the existing HTTPS reverse proxy to forward the single public workbench origin to `http://127.0.0.1:8000`. Preserve streaming: disable upstream response buffering/caching for text streams, use an appropriate read timeout, and forward scheme/host headers. Configure Uvicorn's trusted forwarded proxy addresses for the actual Docker bridge/host proxy path; do not blindly trust arbitrary forwarded headers. Do not add a route to Magpie, PostgreSQL or Redis. Access logs must omit callback query strings, cookies, Authorization headers and bodies; HTTPS terminates at the existing proxy.
7. Validate sign in/callback, administrator preregistration, roster/department authorization and model catalog under the real HTTPS origin. Finally, with explicit operator authorization and purchased model access, perform one minimal model stream; retain only status/policy/model identifiers, never request content or credentials. Confirm unauthorized/unassigned access is denied and a request ends cleanly. Until then, the three chains (public HTTPS/auth, published policy, real provider inference) remain unaccepted.

## Usage projection and coverage

Run one `python -m ajazz_workbench.usage_projection` worker for `DINGTALK_CORP_ID` on the private network. Verify the replay safeguards before enabling replay. Migrate PostgreSQL to the head reported by `alembic heads` in the approved candidate image, then verify with `alembic current --check-heads`. This release requires `0015_usage_denial_aliases` on both source and restore databases. Pause archive jobs and stop the old usage projector before migrating so the verified receipt backfill includes all committed retries. Install the new archive reader, API and usage projector before enabling the producer and resuming archive jobs. See the [monthly archive rollout and restore procedure](monthly-archive.md). The worker accepts the unversioned backlog and versions 1 and 2. The linked gateway producer emits v2 with a request ID; older recordings can legitimately lack that ID and queue wait. Setting `USAGE_VERSIONED_EVENTS_ENABLED=false` on the API emits the original wire format, which cannot supply this new linkage. Keep the compatible worker when switching the producer format. To pause replay, stop the worker with `SIGTERM`.

Each batch takes up to 50 entries. PostgreSQL commits the call and its projection receipt together before Redis acknowledgement. Reconcile `usage_projection_receipts` by enterprise and event ID. Legacy event IDs are the Redis Stream IDs. Version 1 uses the producer UUID and records the first applied Stream ID. The worker reclaims interrupted deliveries after 30 seconds idle. The call ledger accepts the preceding 12 calendar months, including the cutoff instant in UTC. On leap day the corresponding date in the prior year is February 28. Automatic expiry is disabled until verified archival is available. The admin report still queries the most recent 30 days.

`usage_projection_outside_retention` identifies an older source by Stream key and ID. List entries awaiting disposition with `XPENDING <stream> projection - + 100 outside-retention`. These entries remain pending with their original payload while newer calls continue. `usage_projection_invalid_event` identifies a quarantined source and reason. The Redis hash `<stream>:dead-letter` maps source ID to reason. The worker stores this record, marks the coverage gap and emits the warning before acknowledging the source. If quarantine storage is unavailable, `usage_projection_dead_letter_failed` identifies the stream. Its `dead-letter-retry` consumer keeps the source pending and gives fresh batches a turn between retries.

At 10,000 queued entries the recorder refuses new metadata and marks a gap. Monitor `usage_event_write_failed`, `usage_projection_retry`, and `usage_projection_missing_pending` alongside the quarantine and retention warnings. Preserve the original stream, consumer group and coverage markers. Back up the Redis and PostgreSQL stores together.

Coverage is based on verified Redis ingestion, not wall-clock time, inference success, or an empty queue alone. Compare the last verified stream time to the query end to assess lag; no heartbeat advances the watermark during silence. Coverage assumes the single API process in this Compose bundle: after it restarts, it cannot attest the previous process's collection window and begins a new window with the first successful append. A Redis restart or an unaccounted stream change invalidates continuity. Keep coverage unknown when it cannot be verified. Projection is best effort and must never retry an employee's inference request.

### Internal usage estimates

`USAGE_PRICE_SCHEDULE` is an optional JSON array in the raw `api.env`. Each entry has `model_id` (the exact workbench model ID), `version`, `effective_at` (RFC 3339 with timezone), `input_usd_per_million`, and `output_usd_per_million` (decimal strings up to eight fractional digits). For each model, use unique versions and effective times. The latest applicable entry is snapshotted when a call starts. Leave `[]` until prices are approved; a missing price or confirmed receipt leaves an estimate unknown. Prior rows are not backfilled. The report is an internal estimate, not a Magpie/provider invoice.

For rollout, migrate PostgreSQL to the latest Alembic revision, then replace the projection worker before enabling the new API's rates. Otherwise an old worker cannot interpret the new event field. Check pricing with an authorized test call and verify its estimate, price version and call-time department in the admin reports.

## Persistence, updates and recovery

The standalone project name isolates its `postgres_data` and `redis_data` named volumes from development. Magpie's private `/config` bind directory persists provider/gateway credentials, configuration and usage state. Redis AOF fsync every second can lose roughly the latest second in a host crash; it is not a backup. Keep DB, Redis and Magpie state on backed up encrypted storage with restricted access and retention. Do not put gateway state or DB dumps into Git. Stop writers or use service appropriate consistent snapshots; a live file copy of PostgreSQL or Redis AOF is not a verified backup. Test a restore in a private rehearsal environment.

For changes, back up first, record the current image digest and policy version, prepare new private files, run the offline checks, recreate affected services and republish policy as required. Compose secrets can retain the old inode after atomic file replacement: use `up -d --force-recreate api` for changed deployment/key files, and recreate Redis for a replaced Redis config. Magpie state files are in a directory bind, so normal atomic file updates are visible; restart Magpie after manual provider/settings edits. PostgreSQL's credential file is used at initial database creation only: changing that file does not rotate an existing database role. Coordinate SQL role rotation with the API database URL. Rotate the gateway key through stdin using `gateway-key rotate <recorded-id> --key -` with stdout redirected to `/dev/null` as during provisioning (rotation prints the token too), update the API token file, then recreate API; plan a maintenance interval for the cutover.

Stop the stack with `docker compose --env-file .env -f compose.yaml down` when necessary. Do not add `-v`: it deletes named DB/Redis volumes. Roll back an application image/policy only after checking database migration compatibility and restoring a consistent backup if required.

For the model access upgrade, first run the new publisher with the **currently effective** private deployment file and version. It adopts the existing Redis grants and counters without resetting quota; if the parity check fails, stop and reconcile the active policy before proceeding. Do not enable management writes until all old APIs and publishers have exited and the upgraded inference paths have passed verification. A repeat publish does not remove management overrides.

If recovery requires a rollback, freeze management and deployment writes, and preserve the Redis access revisions and audit alongside the gateway ledger. If the candidate cannot enforce the saved model access rules, keep both employee inference routes closed, including from internal clients; restoring an older image or a pre-revocation Redis snapshot is not grounds to reopen inference. Reopen only on a compatible version after checking the latest persisted revocations and admission.

## Local evidence for the Magpie interface

Inspected offline: `/private/tmp/ajazz-magpie-local.zexvs9lc/magpie --help`, command help, `settings list --json`, and `go version -m`; the local source checkout at `$HOME/Documents/New project/magpie` reports commit **`6f86d8efffb471962b471563973e9f8753e6ce91`**. The binary reports that revision with **`vcs.modified=true`**, version `v0.1.4842+dirty`, `GOOS=darwin`, `GOARCH=arm64`. This is interface evidence, not a release image attestation.

The inspected `Dockerfile` declares `/magpie` as entrypoint, `serve` as CMD, UID/GID 65532 and `/config` with `XDG_CONFIG_HOME=/config`; `internal/appdir/appdir.go` appends `/magpie`, so actual files are `/config/magpie/settings.json` and `providers.json`. `internal/provider/provider.go` defines `chat`, `key`, `models`, `listOff` and the top level `providers` object. `internal/settings/settings.go` and `otel.go` define the privacy/OTLP fields and overrides used here. CLI help confirms `healthcheck --addr`, `gateway-key add/rotate --key -`, and gateway key restrictions. Recheck those contracts against the operator supplied immutable Linux image before deployment.
