"""#11 local release drills (existing isolated Compose deployment; never starts a project).

Preferred, from the workbench root AFTER business-entry smoke and projection drain:

  python3 deploy/release_preview.py smoke alerts  --evidence /tmp/11/drills
  python3 deploy/release_preview.py smoke archive --evidence /tmp/11/drills

That wrapper calls run_drill(compose_argv, mode, logs, env) and checks inventory.
From deploy/acceptance, to rerun just one drill on the same existing project:

  python3 release_drills.py alerts  --project ajazz-audit11-smoke --logs /tmp/11/drills
  python3 release_drills.py archive --project ajazz-audit11-smoke --logs /tmp/11/drills

The standalone command uses the release wrapper's private fixture state, Compose
file and owner checks, not shell secrets or production configuration. Run it only
while the wrapper is idle. Each invocation creates a fresh evidence subdirectory.

Only ajazz-audit11-smoke and ajazz-audit11-preview on a local Unix Docker socket.
Alerts needs both running projections, Redis, projection-alerts and alert-receiver
(the released local receiver); the receiver must share the poller's network namespace.
After a healthy baseline it stops only the two verified worker containers and restarts
them, even on timeout. Allow ~2 min. An interrupted host process may require manually
starting those two workers. Receipt pairs must be new and refer to the same incident.

Archive needs postgres (fixture role postgres, internal trust, DB ajazz_workbench),
API image with alembic and the released archive module, and a project-owned named
volume mounted RW at /nas in api. The quiescent smoke DB must contain all four real
business categories in audit11-local and a linked model call. pg_dump copies only
the two real tables to a NEW migrated sample DB; only the copy's partition timestamps
are aged into one expired month. No invented events, clock overrides or --cleanup.
Restore targets a second newly migrated DB. DBs and NAS sample stay on the disposable
project until its owner's teardown; reruns use fresh UUIDs. Logs retain receipts and
manifest, not audit payloads. The local volume and local receiver are not evidence
of NAS persistence, Tencent delivery, or permission to operate a target deployment.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

PROJECTS = ("ajazz-audit11-smoke", "ajazz-audit11-preview")
WORKERS = ("usage-projection", "audit-projection")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(file, value):
    file.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


class Stack:
    def __init__(self, compose, env, evidence):
        self.env = dict(env)
        self.compose = list(map(str, compose))
        self.evidence = evidence
        idx = self.compose.index("compose")
        self.docker = self.compose[:idx]
        # Do not contact a daemon via an inherited remote host, context, or -H flag.
        require(
            Path(self.docker[0]).name == "docker"
            and (
                len(self.docker) == 1 or (len(self.docker) == 3 and self.docker[1] == "--context")
            ),
            "only a local docker context is supported",
        )
        require(
            not self.env.get("DOCKER_HOST") or self.env["DOCKER_HOST"].startswith("unix:///"),
            "refusing non-local Docker host",
        )
        endpoint = self.cmd(
            self.docker + ["context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]
        )
        require(endpoint.startswith("unix:///"), "refusing non-local Docker context")
        require(
            self.compose.count("-p") == 1 and self.compose.count("-f") == 1,
            "use the explicit release preview project and Compose file",
        )
        self.project = self.compose[self.compose.index("-p") + 1]
        fixture_file = Path(__file__).resolve().parents[1] / "compose.release-local.yaml"
        require(
            self.project in PROJECTS
            and Path(self.compose[self.compose.index("-f") + 1]).resolve() == fixture_file,
            "expected ajazz-audit11-smoke or ajazz-audit11-preview release Compose file",
        )
        self.ids = {}
        self.images = {}

    def cmd(self, args, timeout=120):
        result = subprocess.run(
            args, check=False, env=self.env, text=True, capture_output=True, timeout=timeout
        )
        if result.returncode:
            # Fixture tool failures kept in full in a restricted per-run directory.
            (self.evidence / "command-failure.log").write_text(result.stdout + result.stderr)
            raise RuntimeError(
                f"{Path(args[0]).name} exited {result.returncode}; see {self.evidence}/command-failure.log"
            )
        return result.stdout.strip()

    def inspect(self, kind, name):
        return json.loads(self.cmd(self.docker + [kind, "inspect", name]))[0]

    def bind(self, service):
        ident = self.cmd(self.compose + ["ps", "-q", "--status", "running", service])
        require(re.fullmatch(r"[a-f0-9]{12,64}", ident), f"need exactly one running {service}")
        info = self.inspect("container", ident)
        labels = info["Config"]["Labels"]
        require(
            labels.get("com.docker.compose.project") == self.project
            and labels.get("com.docker.compose.service") == service
            and info["State"]["Running"]
            and self.env.get("RELEASE_OWNER")
            and labels.get("io.ajazz.preview.owner") == self.env["RELEASE_OWNER"],
            f"wrong or stopped {service}",
        )
        self.ids[service] = ident
        self.images[service] = info["Image"]
        return info

    def exec(self, service, *cmd, env=None):
        args = self.docker + ["exec"]
        for k, v in (env or {}).items():
            args.extend(["-e", f"{k}={v}"])
        return self.cmd(args + [self.ids[service], *cmd])


def heartbeat_pairs(rows):
    for name in ("usage", "audit"):
        matching = [r for r in rows if r["projection"] == name and r["reason"] == "heartbeat"]
        if len(matching) != 2:
            return False
        first, last = matching
        if not (
            first["status"] == "firing"
            and last["status"] == "resolved"
            and first["startsAt"] == last["startsAt"] < last["endsAt"]
        ):
            return False
    return True


def until(check, message):
    end = time.monotonic() + 100
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= end:
            raise TimeoutError(message)
        time.sleep(1)


def alerts(stack):
    for name in (*WORKERS, "projection-alerts", "alert-receiver"):
        stack.bind(name)

    # Receiver commits each accepted notification once. A rowid cursor excludes stale receipts.
    def received(after=0):
        query = """SELECT rowid,projection,reason,status,
            strftime('%Y-%m-%dT%H:%M:%SZ', start, 'unixepoch') AS startsAt,
            CASE WHEN finish=0 THEN '0001-01-01T00:00:00Z' ELSE
            strftime('%Y-%m-%dT%H:%M:%SZ', finish, 'unixepoch') END AS endsAt
            FROM receipts WHERE rowid>? AND reason='heartbeat' ORDER BY rowid"""
        code = (
            "import sqlite3,json,sys; c=sqlite3.connect('file:/var/lib/alerts/receipts.db?mode=ro',uri=True); "
            "c.row_factory=sqlite3.Row; print(json.dumps([dict(r) for r in c.execute(sys.argv[1],(int(sys.argv[2]),))]))"
        )
        return json.loads(stack.exec("alert-receiver", "python", "-Ic", code, query, str(after)))

    def metrics(label, alarm):
        text = stack.exec("projection-alerts", "cat", "/var/lib/alerts/projection.prom")
        (stack.evidence / f"{label}.prom").write_text(text + "\n")
        lines = set(text.splitlines())
        stamp = re.search(r"^ajazz_projection_sample_timestamp_seconds (\d+)$", text, re.MULTILINE)
        ages = dict(
            re.findall(
                r'^ajazz_projection_heartbeat_seconds\{projection="(audit|usage)"\} (-?\d+)$',
                text,
                re.MULTILINE,
            )
        )
        fresh_workers = set(ages) == {"audit", "usage"} and all(
            0 <= int(age) <= 15 for age in ages.values()
        )
        drained = all(
            f'ajazz_projection_{field}{{projection="{worker}"}} 0' in lines
            for worker in ("usage", "audit")
            for field in (
                "depth",
                "oldest_seconds",
                "pending",
                "lag",
                "dead_letters",
                "coverage_gap",
                "gap_at",
                "repeated_db_error_at",
            )
        )
        return (
            stamp
            and abs(time.time() - int(stamp[1])) <= 20
            and (alarm or (fresh_workers and drained))
            and "ajazz_projection_notifications_pending 0" in lines
            and all(
                f'ajazz_projection_alarm{{projection="{p}",reason="heartbeat"}} {alarm}' in lines
                and f'ajazz_projection_alarm{{projection="{p}",reason="telemetry"}} 0' in lines
                for p in ("usage", "audit")
            )
        )

    until(lambda: metrics("healthy", 0), "no fresh, healthy projection baseline")
    cursor = max((r["rowid"] for r in received()), default=0)
    workers = [stack.ids[s] for s in WORKERS]
    try:
        stack.cmd(stack.docker + ["stop", *workers])

        def firing():
            rows = received(cursor)
            save(stack.evidence / "receiver.json", rows)
            return {r["projection"] for r in rows if r["status"] == "firing"} == {
                "usage",
                "audit",
            } and metrics("stopped", 1)

        until(firing, "missing fresh heartbeat firing receipts")
    finally:
        stack.cmd(stack.docker + ["start", *workers])

    def recovered():
        rows = received(cursor)
        save(stack.evidence / "receiver.json", rows)
        return rows if heartbeat_pairs(rows) and metrics("recovered", 0) else None

    return {
        "receiver": "local-loopback",
        "receipts": until(recovered, "missing matched recovery receipts"),
    }


def check_archive(sample, receipt, restored, readback):
    categories = sample["categories"]
    require(
        set(categories) == {"auth", "system", "model", "skill"} and min(categories.values()) > 0,
        "missing business categories from actual smoke",
    )
    counts = {"audit_log": sum(categories.values()), "usage_calls": sample["usage_calls"]}
    require(
        sample == readback
        and counts["usage_calls"] > 0
        and counts == receipt["rows"] == restored["restored"],
        "restored sample differs from smoke",
    )
    require(
        receipt["removed"] == {} and restored["batches"] == 1,
        "unexpected cleanup or archive history",
    )
    require(
        re.fullmatch(r"00000001-[0-9a-f]{64}", receipt["batch"])
        and re.fullmatch(r"[0-9a-f]{64}", receipt.get("linked_pairs_sha256", ""))
        and receipt["linked_pairs"] > 0
        and receipt["unknown_scope"] == 0,
        "missing linked, scoped model sample or invalid batch",
    )
    for name in (
        "month",
        "batch",
        "linked_pairs",
        "linked_pairs_sha256",
        "unknown_scope",
        "audit_legacy_null",
        "usage_legacy_null",
    ):
        require(receipt[name] == restored[name], "restored receipt differs: " + name)


def archive(stack):
    pg = stack.bind("postgres")
    api = stack.bind("api")
    networks = pg["NetworkSettings"]["Networks"]
    require(
        networks and all(stack.inspect("network", n)["Internal"] for n in networks),
        "postgres must be on internal-only fixture network(s)",
    )
    mounts = [m for m in api["Mounts"] if m["Destination"] == "/nas"]
    require(
        len(mounts) == 1 and mounts[0]["Type"] == "volume" and mounts[0]["RW"],
        "need RW named /nas volume",
    )
    nas = stack.inspect("volume", mounts[0]["Name"])
    labels = nas.get("Labels") or {}
    require(
        nas["Driver"] == "local"
        and not nas.get("Options")
        and labels.get("com.docker.compose.project") == stack.project
        and labels.get("io.ajazz.preview.owner") == stack.env["RELEASE_OWNER"],
        "need project-owned local NAS substitute, never an external mount",
    )
    dataset = uuid4()
    source, target = [f"drill11_{dataset.hex}_{suffix}" for suffix in ("src", "dst")]
    online = "ajazz_workbench"

    def sql(db, query):
        return stack.exec(
            "postgres",
            "psql",
            "-XqAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            db,
            "-c",
            query,
        )

    def sample(db):
        return json.loads(
            sql(
                db,
                """SELECT json_build_object('categories',(SELECT coalesce(json_object_agg(category,n),'{}')
            FROM (SELECT category,count(*) n FROM audit_log GROUP BY 1) a), 'usage_calls',(SELECT count(*) FROM usage_calls),
            'foreign_scope',(SELECT count(*) FROM audit_log WHERE detail_json->>'enterprise_id' IS DISTINCT FROM 'audit11-local') +
            (SELECT count(*) FROM usage_calls WHERE enterprise_id IS DISTINCT FROM 'audit11-local'),
            'audit_content_sha256',(SELECT encode(sha256(convert_to(coalesce(string_agg((to_jsonb(a)-'created_at')::text,
                E'\\n' ORDER BY id),''),'UTF8')),'hex') FROM audit_log a),
            'usage_content_sha256',(SELECT encode(sha256(convert_to(coalesce(string_agg((to_jsonb(u)-'started_at')::text,
                E'\\n' ORDER BY enterprise_id,call_id),''),'UTF8')),'hex') FROM usage_calls u))""",
            )
        )

    original = sample(online)
    require(
        not original["foreign_scope"]
        and original["usage_calls"] > 0
        and set(original["categories"]) == {"auth", "system", "skill", "model"},
        "need quiescent audit11-local smoke data",
    )
    save(stack.evidence / "smoke-before.json", original)
    for db in (source, target):
        stack.exec("postgres", "createdb", "-U", "postgres", "-T", "template0", db)
        stack.exec(
            "api",
            "python",
            "-I",
            "-m",
            "alembic",
            "upgrade",
            "head",
            env={"DATABASE_URL": f"postgresql+asyncpg://postgres@postgres/{db}"},
        )
        empty = sample(db)
        require(not empty["categories"] and not empty["usage_calls"], "new DB not empty")
    # A single pg_dump takes a consistent snapshot of the two released tables. No raw rows in host logs.
    stack.exec(
        "postgres",
        "sh",
        "-ec",
        '''f=$(mktemp); trap 'rm -f "$f"' EXIT
pg_dump -U postgres -Fc --data-only -t public.usage_calls -t public.audit_log -f "$f" ajazz_workbench
pg_restore -U postgres --exit-on-error --single-transaction --data-only -d "$1" "$f"''',
        "copy-smoke",
        source,
    )
    require(sample(source) == original, "sample changed during copy")
    age = "date_trunc('month', now()) - interval '13 months' + interval '1 day'"
    sql(
        source,
        f"BEGIN; SET LOCAL TIME ZONE 'UTC'; UPDATE usage_calls SET started_at={age}; UPDATE audit_log SET created_at={age}; COMMIT",
    )
    month = sql(
        source, "SELECT to_char(min(started_at) AT TIME ZONE 'UTC', 'YYYY-MM') FROM usage_calls"
    )
    identity = sql(
        source,
        "SELECT system_identifier::text||'/'||oid::text FROM pg_control_system(),pg_database WHERE datname=current_database()",
    )
    sql(target, f"COMMENT ON DATABASE {target} IS 'ajazz-archive-restore:{dataset}'")
    root = f"/nas/{dataset}"
    stack.exec(
        "api",
        "python",
        "-Ic",
        "from pathlib import Path;import sys;p=Path(sys.argv[1]);p.mkdir(mode=0o700);(p/'source').write_text(sys.argv[2]+'\\n')",
        root,
        identity,
    )
    env = {
        "ARCHIVE_ID": str(dataset),
        "ARCHIVE_MOUNT": "/nas",
        "ARCHIVE_SOURCE_DSN": f"postgresql://postgres@postgres/{source}",
        "ARCHIVE_RESTORE_DSN": f"postgresql://postgres@postgres/{target}",
    }

    def cli(*cmd):
        return json.loads(
            stack.exec(
                "api", "python", "-I", "-m", "ajazz_workbench.monthly_archive", *cmd, env=env
            )
        )

    receipt = cli("run")
    save(stack.evidence / "archive.json", receipt)
    require(
        receipt["month"] == month and re.fullmatch(r"00000001-[0-9a-f]{64}", receipt["batch"]),
        "wrong sample month or batch",
    )
    require(cli("run") == receipt, "archive rerun did not reuse sample batch")
    pinned = json.loads((stack.evidence / "archive.json").read_text())
    restored = cli("restore", month, "--expect-batch", pinned["batch"])
    save(stack.evidence / "restore.json", restored)
    recovered = sample(target)
    save(stack.evidence / "restored-sql.json", recovered)
    check_archive(original, pinned, restored, recovered)
    require(
        sample(online) == original and sample(source) == original,
        "source counts changed during archive",
    )
    manifest = stack.exec("api", "cat", f"{root}/{month}/{pinned['batch']}/manifest.json")
    manifest_bytes = (manifest + "\n").encode("utf-8")
    (stack.evidence / "manifest.json").write_bytes(manifest_bytes)
    require(
        hashlib.sha256(manifest_bytes).hexdigest() == pinned["batch"][9:],
        "saved manifest digest differs from receipt",
    )
    return {
        "archive": pinned,
        "restored": restored,
        "readback": recovered,
        "sample_db": source,
        "restore_db": target,
        "local_volume": mounts[0]["Name"],
        "dataset": str(dataset),
    }


def run_drill(compose, mode, logs, env):
    require(mode in ("archive", "alerts"), "expected archive or alerts")
    evidence = Path(logs) / (mode + "-" + uuid4().hex[:12])
    evidence.mkdir(mode=0o700, parents=True)
    report = {"mode": mode, "started_at": utc(), "evidence": str(evidence), "status": "FAIL"}
    try:
        stack = Stack(compose, env, evidence)
        report.update(project=stack.project, images=stack.images)
        report.update((alerts if mode == "alerts" else archive)(stack))
        report["status"] = "PASS"
        return report
    except (ValueError, RuntimeError, TimeoutError) as exc:
        report["error"] = str(exc)
        raise
    finally:
        report["finished_at"] = utc()
        save(evidence / "result.json", report)
        print(f"{mode} {report['status']} {evidence}/result.json", flush=True)


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mode", choices=("alerts", "archive"))
    p.add_argument("--project", required=True, choices=PROJECTS)
    p.add_argument("--logs", required=True, type=Path)
    args = p.parse_args()
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from release_preview import Preview

    fixture = Preview(args.project.rsplit("-", 1)[1])
    fixture.load()
    fixture.plan()
    fixture.resources(fixture.owner)
    run_drill(fixture.compose, args.mode, args.logs, fixture.env)


if __name__ == "__main__":
    main()
