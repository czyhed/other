# Local validation metadata service

One employee, one trusted local machine, one named Hermes profile (`validation`), one fixed working directory. This is a **local validation prototype**, not a shared enterprise service, an authentication system, or a sandbox. It doesn't run the model or change Desktop. The only published port is `127.0.0.1:8765`; PostgreSQL 17 is reachable only on the Compose network. Do not expose either service through a proxy, tunnel or LAN binding.

## Launch (macOS)

Requires Docker Desktop with Compose v2+, host Python 3.9+, and the native validation profile. From the checkout, run `scripts/workbench/launch-macos.sh --check` to prepare/verify the dedicated profile before starting the service. Then:

```sh
cd apps/workbench-service
python3 manage.py up
curl --fail http://127.0.0.1:8765/workspace
```

The build installs `requirements.txt` from PyPI inside the API image, not into a Hermes environment. `manage.py` defaults `WORKBENCH_ROOT` to `$HOME/Library/Application Support/Hermes Validation`. It derives the host UID/GID and a private local database secret, passing them to Compose as `WORKBENCH_UID`, `WORKBENCH_GID`, `WORKBENCH_DB_PASSWORD`. No global shell settings or shared Hermes home changes. An alternate absolute root is for separately prepared test editions only. Do not point it at a home directory, a repository, or shared storage.

| Under `WORKBENCH_ROOT` | Owner / use |
| --- | --- |
| `hermes/profiles/validation/`, `desktop/`, `runtime/` | Native edition. Never mounted in the service. |
| `files/` | Fixed **host** cwd returned to Desktop. Never mounted. |
| `bundle/<name>/` | Operator-approved, complete skill packages; read-only in container. |
| `skills/` | Native `skills.external_dirs` root. Assignment creates one relative symlink here. |
| `.workbench-db-password` | Generated once, owner-only. Keep with the edition; don't publish it. |

The workspace UUID and assignments live in the Compose project’s `metadata` PostgreSQL volume. `python3 manage.py down` stops the stack and preserves the volume. `python3 manage.py up` resumes it. A volume already bound to a different cwd/profile is refused, never silently reused. Destroying the volume is not a normal reset; it loses UUID and assignment ownership. Unassign managed skills before intentionally retiring an edition.

## Assign a real package

The operator must review and provision the actual package; there is no upload, URL installer or arbitrary path argument. Example from this directory, using a real optional skill from the checkout. Copy **only if the destination does not exist**:

```sh
ROOT="${WORKBENCH_ROOT:-$HOME/Library/Application Support/Hermes Validation}"
NAME=one-three-one-rule
# mkdir fails closed on an existing file, directory or symlink.
mkdir -m 700 "$ROOT/bundle/$NAME" && cp -R "../../optional-skills/communication/$NAME/." "$ROOT/bundle/$NAME/"
python3 manage.py assign "$NAME"
curl --fail http://127.0.0.1:8765/workspace
curl --fail "http://127.0.0.1:8765/skills/$NAME/SKILL.md"
```

Start a **new validation conversation** with cwd `files/` and ask Hermes to view `one-three-one-rule`. The service projects the entire package, including references/scripts/assets, not just a metadata row. To revoke it:

```sh
python3 manage.py unassign "$NAME"
curl -i "http://127.0.0.1:8765/skills/$NAME/SKILL.md"  # 404
python3 manage.py down
```

The source stays in `bundle/`. Revocation changes subsequent discovery, not content already present in conversation history. Hermes's project convention (`.hermes/skills` or `.agents/skills`) requires the nearest Git root to be explicitly trusted. This edition instead **explicitly opts in** to `skills.external_dirs` in the private profile; it does not create a Git repo, trust the cwd, or write skill files into it. Hermes can log a diagnostic about a resolved path outside the skills directory because the relative link resolves into the sibling approved bundle. Use a unique skill name: normal Hermes precedence still applies to a same-named bundled/profile/project skill. Assignment is not a general denylist of built-in skills.

### Package and recovery contract

- Direct child package name: lowercase ASCII letters/digits and internal hyphens, max 64. `SKILL.md` must be regular UTF-8 (≤512 KiB), with matching YAML `name`, a nonempty `description`, and instructions. Nested packages, symlinks, hardlinked files, and special files are rejected. The API serves the raw document as `text/plain`; it never executes or renders the package.
- The employee/operator and their OS account, bundle contents, host filesystem and Docker are trusted. Keep the bundle and projection private; don't edit assigned packages in place. Unassign, review/replace, then reassign. The service doesn't police a process with the same local account or prevent the employee from invoking other Hermes features.
- Assign and unassign are idempotent. Local CLI mutations are serialized by a database row lock. Postgres records the intended state before projection; startup/command retry replays pending changes. A conflicting user file is never removed or overwritten. A drifted projection is an error, not permission to adopt an unrelated file. If startup fails after a formerly approved bundle is removed, run `manage.py unassign NAME` with its database running, then `manage.py up`. Restore/move any conflicting file yourself after inspecting it; don't reset the DB to fix a path conflict.

## Read-only API

`GET /workspace` → `200 application/json`. Example (`id` is persisted, `cwd` is an absolute host path):

```json
{"id":"5bfb04c1-e551-41f3-aa20-c2de4737561e","profile":"validation","cwd":"/Users/example/Library/Application Support/Hermes Validation/files","skills":[{"name":"one-three-one-rule","description":"1-3-1 decision briefs: problem, three options, one pick.","href":"/skills/one-three-one-rule/SKILL.md"}]}
```

`GET /skills/{name}/SKILL.md` → `200 text/plain; charset=utf-8` for an assigned package, `404` for unassigned/unknown names, `409` for a damaged assignment. Empty workspace: `skills: []`. The service does not accept workspace, identity, cwd, filesystem paths or assignment writes from the UI. Fetch via trusted native main-process networking without an `Origin`; there is no cross-origin browser access (`Origin: null` denied), wildcard CORS, or unauthenticated HTTP admin. A loopback Host allowlist limits DNS rebinding; localhost is **not** a multi-user identity boundary.

## Verification

```sh
# From apps/workbench-service, with port 8765 FREE. Creates/tears down its own
# temp filesystem, Compose project and volume, never the native employee state.
python3 verify_service.py
# With a checkout-compatible Hermes Python (includes PyYAML):
python verify_packages.py
python verify_hermes.py
```

The full-stack smoke check uses real HTTP, the assignment CLI and PostgreSQL; recreates the stack; checks UUID/assignment persistence, skill content, rejection cases and revocation. The offline Hermes check uses a real optional package and `skill_view` in fresh processes with temporary HOME/profile/cwd; it does not call a model or need credentials.
