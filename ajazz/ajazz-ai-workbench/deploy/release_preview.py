"""Local-only release gate. Never discovers, adopts, or operates a server deployment."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, build_opener

DEPLOY = Path(__file__).resolve().parent
ROOT = DEPLOY.parent
ACCEPT = DEPLOY / "acceptance"
SERVICES = {
    "edge",
    "api",
    "postgres",
    "redis",
    "usage-projection",
    "audit-projection",
    "alert-receiver",
    "projection-alerts",
    "migrate",
}
OWNER = "io.ajazz.preview.owner"
PROJECT = "com.docker.compose.project"
DOCKER = ["docker", "--context", "desktop-linux"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_inventory(services, port):
    require(set(services) == SERVICES, f"inventory mismatch: {sorted(set(services) ^ SERVICES)}")
    for name, service in services.items():
        ports = service.get("ports", [])
        if name == "edge":
            require(
                len(ports) == 1
                and ports[0]["host_ip"] == "127.0.0.1"
                and str(ports[0]["published"]) == str(port)
                and ports[0]["target"] == 8000,
                "Edge must publish exactly the reserved loopback port",
            )
        else:
            require(not ports, f"{name}: unexpected published port")
        if name != "migrate":
            require(
                service.get("restart") == "unless-stopped"
                and service.get("healthcheck", {}).get("test"),
                f"{name}: missing restart policy or readiness check",
            )
        else:
            require(service.get("restart") == "no", "migration must be a one-shot job")


def check_admin_assets(client, origin, manifest):
    paths = []

    class AssetLinks(HTMLParser):
        def handle_starttag(self, tag, attrs):
            for key, value in attrs:
                if key in {"src", "href"} and value and value.startswith("/admin/assets/"):
                    paths.append(value)

    with client.open(origin + "/admin/", timeout=5) as response:
        parser = AssetLinks()
        parser.feed(response.read().decode())
        parser.close()
    require(any(p.endswith(".js") for p in paths), "admin static entry has no same-origin JS")
    require(all(path in manifest for path in paths), "admin asset missing from build")
    # Abandon successful asset responses with bytes still in flight. A single request
    # can miss the race between the peer disconnect and the relay's half-close.
    for _ in range(8):
        for path in paths:
            with client.open(origin + path, timeout=5) as response:
                require(response.status == 200 and response.read(1), "invalid admin asset")
    for path in paths:
        size, digest = manifest[path]
        with client.open(origin + path, timeout=5) as response:
            body = response.read()
            require(
                response.status == 200
                and len(body) == size
                and hashlib.sha256(body).hexdigest() == digest,
                f"admin asset differs from build: {path}",
            )
    return paths


def output(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def now():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


class Preview:
    def __init__(self, mode):
        # One window for this invocation, including startup and the work between inventory checks.
        self.edge_log_since = datetime.now(timezone.utc).isoformat()
        self.project = "ajazz-audit11-" + mode
        self.port = {"smoke": 21113, "preview": 21443}[mode]
        self.origin = f"https://127.0.0.1:{self.port}"
        self.state = Path.home() / ".local/state" / self.project
        self.image = self.project + ":candidate"
        self.compose = DOCKER + [
            "compose",
            "--env-file",
            "/dev/null",
            "-p",
            self.project,
            "-f",
            str(DEPLOY / "compose.release-local.yaml"),
        ]
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
        endpoint = output(
            [
                "docker",
                "context",
                "inspect",
                "desktop-linux",
                "--format",
                "{{.Endpoints.docker.Host}}",
            ],
            env=self.env,
        )
        require(endpoint.startswith("unix:///"), "a local Docker Desktop socket is required")

    def compose_out(self, *args):
        return output(self.compose + list(args), env=self.env)

    def compose_run(self, *args):
        subprocess.run(self.compose + list(args), env=self.env, check=True)

    def resources(self, owner=None):
        # Include exact project labels AND conflicting default names, even when unlabeled.
        for kind, command in [
            ("container", ["ps", "-a"]),
            ("network", ["network", "ls"]),
            ("volume", ["volume", "ls"]),
        ]:
            rows = output(
                DOCKER
                + command
                + ["--format", "{{.Name}}" if kind != "container" else "{{.Names}}"],
                env=self.env,
            ).splitlines()
            names = {
                r
                for r in rows
                if r == self.project or r.startswith((self.project + "-", self.project + "_"))
            }
            names.update(
                output(
                    DOCKER
                    + command
                    + [
                        "--filter",
                        f"label={PROJECT}={self.project}",
                        "--format",
                        "{{.Names}}" if kind == "container" else "{{.Name}}",
                    ],
                    env=self.env,
                ).splitlines()
            )
            for name in names:
                require(owner, f"project is not fresh: {name}")
                key = ".Config.Labels" if kind == "container" else ".Labels"
                labels = (
                    json.loads(
                        output(
                            DOCKER + [kind, "inspect", name, "--format", "{{json " + key + "}}"],
                            env=self.env,
                        )
                    )
                    or {}
                )
                require(
                    labels.get(OWNER) == owner and labels.get(PROJECT) == self.project,
                    f"ownership mismatch: {name}; stop without modifying it",
                )

    def load(self):
        require(
            self.state.is_dir()
            and not self.state.is_symlink()
            and self.state.stat().st_uid == os.getuid()
            and self.state.stat().st_mode & 0o077 == 0,
            "missing or nonprivate preview directory",
        )
        data = json.loads((self.state / "instance.json").read_text())
        require(data["checkout"] == str(ROOT), "use the checkout that started this project")
        self.owner = data["owner"]
        self.env.update(
            RELEASE_OWNER=self.owner,
            RELEASE_VERIFIER=data["verifier"],
            RELEASE_PORT=str(self.port),
            RELEASE_IMAGE=self.image,
            RELEASE_STATE=str(self.state),
            RELEASE_PRICES=json.dumps(json.loads((ACCEPT / "release-prices.json").read_text())),
        )
        return data

    def create(self):
        self.resources()
        require(
            not output(DOCKER + ["image", "ls", "-q", self.image], env=self.env),
            "candidate image name already in use",
        )
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", self.port))
        self.state.mkdir(mode=0o700, parents=True, exist_ok=False)
        secret = secrets.token_urlsafe(30)
        (self.state / "super.txt").write_text(secret + "\n")
        (self.state / "admin.txt").write_text(secrets.token_urlsafe(30) + "\n")
        sys.path.insert(0, str(ROOT / "backend/app"))
        from ajazz_admin.provision import PREFIX, derive

        salt = secrets.token_bytes(16)
        data = {
            "checkout": str(ROOT),
            "owner": secrets.token_hex(16),
            "verifier": f"{PREFIX}{salt.hex()}${derive(secret, salt).hex()}",
        }
        (self.state / "instance.json").write_text(json.dumps(data))
        self.load()
        # A private root + IP-SAN leaf works with both macOS LibreSSL and container OpenSSL.
        # No trust-store installation. Discard the issuer's private key immediately.
        config = (
            "[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=loopback preview\n"
            "[ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\n"
            "subjectKeyIdentifier=hash\n[leaf]\nsubjectAltName=IP:127.0.0.1\n"
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n"
        )
        (self.state / "cert.cnf").write_text(config)

        def openssl(*args):
            subprocess.run(["openssl", *args], cwd=self.state, check=True)

        try:
            openssl(
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "14",
                "-config",
                "cert.cnf",
                "-subj",
                "/CN=Isolated preview root",
                "-extensions",
                "ca",
                "-keyout",
                "ca.key",
                "-out",
                "cert.pem",
            )
            openssl(
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-config",
                "cert.cnf",
                "-keyout",
                "key.pem",
                "-out",
                "server.csr",
            )
            openssl(
                "x509",
                "-req",
                "-days",
                "14",
                "-in",
                "server.csr",
                "-CA",
                "cert.pem",
                "-CAkey",
                "ca.key",
                "-CAcreateserial",
                "-extfile",
                "cert.cnf",
                "-extensions",
                "leaf",
                "-out",
                "server.pem",
            )
        finally:
            (self.state / "ca.key").unlink(missing_ok=True)
        # Individual files mounted read-only. The host parent remains 0700.
        for filename in ("cert.pem", "server.pem", "key.pem"):
            (self.state / filename).chmod(0o444)

    def plan(self):
        cfg = json.loads(self.compose_out("--profile", "operations", "config", "--format", "json"))
        services = cfg["services"].copy()
        job = services.pop("backup-postgres")
        require(job["image"] == "postgres:16-alpine" and not job.get("ports"), "invalid backup job")
        check_inventory(services, self.port)
        require(
            set(cfg["networks"]) == {"default", "loopback"}
            and cfg["networks"]["default"].get("internal") is True,
            "stores and workers require the internal network",
        )
        require(
            cfg["networks"]["loopback"]["driver_opts"][
                "com.docker.network.bridge.enable_ip_masquerade"
            ]
            == "false",
            "edge masquerading must be disabled",
        )
        for name, service in cfg["services"].items():
            for mount in service.get("volumes", []):
                if mount["type"] == "volume" and mount["source"] in cfg["volumes"]:
                    continue
                allowed = {"api": {"server.pem", "cert.pem", "key.pem"}, "edge": {"cert.pem"}}
                filename = Path(mount["source"]).name
                require(
                    mount["type"] == "bind"
                    and mount.get("read_only")
                    and filename in allowed.get(name, set())
                    and mount["source"] == str(self.state / filename)
                    and mount["target"] == "/tls/" + filename,
                    f"{name}: unexpected host mount",
                )
            if name == "projection-alerts":
                require(
                    service.get("network_mode") == "service:alert-receiver",
                    "monitor must share receiver loopback",
                )
            else:
                require(
                    set(service.get("networks", {}))
                    == ({"loopback"} if name == "edge" else {"default"}),
                    f"{name}: unexpected network",
                )
        require(
            all(
                not v.get("external")
                and not v.get("driver_opts")
                and v["name"].startswith(self.project + "_")
                for v in cfg["volumes"].values()
            ),
            "volumes must be isolated project storage",
        )

    def build(self):
        for image in (
            "python:3.12-slim",
            "ajazz-admin-compose-rehearsal:2a28c9e3c2",
            "postgres:16-alpine",
            "redis:7-alpine",
        ):
            output(DOCKER + ["image", "inspect", image, "--format", "{{.Id}}"], env=self.env)
        # Vite loads dotenv files even with a clean process environment. Never bundle a local override.
        for name in (".env", ".env.local", ".env.production", ".env.production.local"):
            require(
                not (ROOT / "frontend/admin-web" / name).exists(),
                "remove private Vite override before building",
            )
        subprocess.run(
            ["npm", "run", "build", "--workspace", "@ajazz/admin-web", "--", "--base=/admin/"],
            cwd=ROOT,
            env=self.env,
            check=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            backend = ROOT / "backend"
            for relative in output(
                ["git", "-C", str(backend), "ls-files", "app", "migrations"]
            ).splitlines():
                source = backend / relative
                require(source.is_file() and not source.is_symlink(), "invalid tracked build input")
                (dest / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest / relative)
            for file in ("requirements.txt", "alembic.ini"):
                shutil.copyfile(ROOT / "backend" / file, dest / file)
            (dest / "acceptance").mkdir()
            for file in (
                "release_edge.py",
                "release_fixture.py",
                "release_health.py",
                "release_contracts.py",
                "release-prices.json",
                "release-prices.previous.json",
            ):
                shutil.copyfile(ACCEPT / file, dest / "acceptance" / file)
            shutil.copytree(ROOT / "frontend/admin-web/dist", dest / "admin-site")
            revision = output(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
            digest = hashlib.sha256()
            assets = {}
            for file in sorted(f for f in dest.rglob("*") if f.is_file()):
                relative = file.relative_to(dest)
                data = file.read_bytes()
                checksum = hashlib.sha256(data)
                digest.update(str(relative).encode() + b"\0" + checksum.digest())
                if relative.parts[:2] == ("admin-site", "assets"):
                    path = "/admin/" + relative.relative_to("admin-site").as_posix()
                    assets[path] = [len(data), checksum.hexdigest()]
            subprocess.run(
                DOCKER
                + [
                    "build",
                    "--network=none",
                    "--pull=false",
                    "--label",
                    f"{OWNER}={self.owner}",
                    "--label",
                    f"org.opencontainers.image.revision={revision}",
                    "--label",
                    f"io.ajazz.preview.content={digest.hexdigest()}",
                    "--label",
                    "io.ajazz.preview.assets=" + json.dumps(assets, separators=(",", ":")),
                    "-t",
                    self.image,
                    "-f",
                    str(DEPLOY / "Dockerfile.release-local"),
                    str(dest),
                ],
                env=self.env,
                check=True,
            )
            image_id = output(
                DOCKER + ["image", "inspect", self.image, "--format", "{{.Id}}"], env=self.env
            )
            (self.state / "image-id").write_text(image_id)

    def start(self):
        self.create()
        self.plan()
        self.build()
        self.compose_run("up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "150")

    def backup(self, logs):
        """Prove an ops outcome through the same job reporter used by operators."""
        from uuid import NAMESPACE_URL, uuid5

        job = self.compose_out(
            "--profile",
            "operations",
            "run",
            "--pull",
            "never",
            "--no-deps",
            "-T",
            "-d",
            "backup-postgres",
        )
        require(re.fullmatch("[0-9a-f]{64}", job), "missing one-shot job ID")
        require(
            output(DOCKER + ["wait", job], env=self.env) == "0", "schema backup did not complete"
        )
        info = json.loads(output(DOCKER + ["inspect", job], env=self.env))[0]
        labels = info["Config"]["Labels"]
        require(
            labels.get(OWNER) == self.owner
            and labels.get(PROJECT) == self.project
            and labels.get("com.docker.compose.service") == "backup-postgres",
            "not the local backup job",
        )
        environment = dict(
            self.env,
            DOCKER_CONTEXT="desktop-linux",
            COMPOSE_DISABLE_ENV_FILE="1",
            COMPOSE_PROJECT_NAME=self.project,
            COMPOSE_FILE=str(DEPLOY / "compose.release-local.yaml"),
        )
        reporter = [sys.executable, "-I", str(DEPLOY / "server/operation_job.py"), "--replay", job]
        # Deliver twice: the admin query must find exactly one terminal outcome.
        for _ in range(2):
            subprocess.run(reporter, env=environment, check=True)
        finished = info["State"]["FinishedAt"]
        operation = str(
            uuid5(
                uuid5(NAMESPACE_URL, "ajazz/audit11-local/operations/postgres"),
                f"backup/{job}/{finished}",
            )
        )
        (logs / "backup-job.json").write_text(
            json.dumps(
                {
                    "job": job,
                    "finished": finished,
                    "operation_id": operation,
                    "image": info["Image"],
                    "exit_code": 0,
                    "deliveries": 2,
                }
            )
        )
        subprocess.run(DOCKER + ["rm", "-v", job], env=self.env, check=True)
        return operation

    def status(self):
        self.plan()
        self.resources(self.owner)
        ids = self.compose_out("ps", "-aq").splitlines()
        require(ids, "empty local project")
        rows = json.loads(output(DOCKER + ["inspect", *ids], env=self.env))
        summary = {}
        expected = (self.state / "image-id").read_text()
        for row in rows:
            name = row["Config"]["Labels"]["com.docker.compose.service"]
            require(name not in summary, f"{name}: expected one instance")
            state = row["State"]
            if name == "migrate":
                require(
                    state["Status"] == "exited" and state["ExitCode"] == 0, "migration incomplete"
                )
            else:
                require(
                    state["Status"] == "running"
                    and state.get("Health", {}).get("Status") == "healthy"
                    and row["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped",
                    f"{name} is not ready",
                )
            image = {"postgres": "postgres:16-alpine", "redis": "redis:7-alpine"}.get(name)
            intended = (
                output(DOCKER + ["image", "inspect", image, "--format", "{{.Id}}"], env=self.env)
                if image
                else expected
            )
            require(row["Image"] == intended, f"{name}: stale image")
            ports = row["HostConfig"]["PortBindings"] or {}
            require(
                ports
                == (
                    {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(self.port)}]}
                    if name == "edge"
                    else {}
                ),
                f"{name}: unexpected runtime ports",
            )
            summary[name] = {
                "image_id": row["Image"],
                "state": state["Status"],
                "health": state.get("Health", {}).get("Status"),
                "restart": row["HostConfig"]["RestartPolicy"]["Name"],
            }
        require(set(summary) == SERVICES, "incomplete runtime inventory")
        self.compose_run(
            "exec", "-T", "api", "python", "-I", "-m", "alembic", "current", "--check-heads"
        )
        self.compose_run("exec", "-T", "api", "python", "-I", "-m", "alembic", "check")
        for setting, value in [
            ("appendonly", "yes"),
            ("appendfsync", "always"),
            ("maxmemory-policy", "noeviction"),
        ]:
            require(
                self.compose_out(
                    "exec", "-T", "redis", "redis-cli", "--raw", "config", "get", setting
                ).splitlines()
                == [setting, value],
                f"Redis {setting} mismatch",
            )
        self.compose_run(
            "exec",
            "-T",
            "api",
            "python",
            "-I",
            "-m",
            "ajazz_workbench.usage_price_check",
            "--previous",
            "/app/acceptance/release-prices.previous.json",
            "/app/acceptance/release-prices.json",
        )
        self.compose_run(
            "exec",
            "-T",
            "api",
            "python",
            "-Ic",
            "import json,os,pathlib; assert json.loads(os.environ['USAGE_PRICE_SCHEDULE']) == json.loads(pathlib.Path('/app/acceptance/release-prices.json').read_text())",
        )

        class LocalOnly(HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None

        client = build_opener(
            LocalOnly(),
            ProxyHandler({}),
            HTTPSHandler(context=ssl.create_default_context(cafile=str(self.state / "cert.pem"))),
        )
        labels = json.loads(
            output(
                DOCKER + ["image", "inspect", expected, "--format", "{{json .Config.Labels}}"],
                env=self.env,
            )
        )
        manifest = labels.get("io.ajazz.preview.assets")
        require(manifest, "missing build asset manifest; rebuild the owned preview")
        paths = check_admin_assets(client, self.origin, json.loads(manifest))
        (probe,) = (
            r["Config"]["Healthcheck"]["Test"]
            for r in rows
            if r["Config"]["Labels"]["com.docker.compose.service"] == "edge"
        )
        require(probe[0] == "CMD", "expected an executable edge readiness probe")
        for _ in range(3):
            self.compose_run("exec", "-T", "edge", *probe[1:])
        edge_log = self.compose_out("logs", "--since", self.edge_log_since, "--no-color", "edge")
        require(
            "Unhandled exception in client_connected_cb" not in edge_log
            and "Traceback" not in edge_log,
            "TLS relay emitted an unhandled exception; inspect the owned edge log",
        )
        result = {
            "time": now(),
            "project": self.project,
            "origin": self.origin,
            "revision": labels["org.opencontainers.image.revision"],
            "content": labels["io.ajazz.preview.content"],
            "services": summary,
            "assets": paths,
        }
        print(json.dumps(result), flush=True)
        return result

    def stop(self):
        self.resources(self.owner)
        self.plan()
        self.compose_run("--profile", "operations", "down", "--volumes", "--timeout", "25")
        if output(DOCKER + ["image", "ls", "-q", self.image], env=self.env):
            labels = json.loads(
                output(
                    DOCKER
                    + ["image", "inspect", self.image, "--format", "{{json .Config.Labels}}"],
                    env=self.env,
                )
            )
            require(labels.get(OWNER) == self.owner, "not removing unowned image")
            subprocess.run(DOCKER + ["image", "rm", self.image], env=self.env, check=True)
        self.resources()
        shutil.rmtree(self.state)

    def accounts(self):
        print(
            f"Superadmin: release-super ({self.state}/super.txt)\nOrdinary admin: release-admin ({self.state}/admin.txt)\n"
            "Private local files; do not paste their contents into logs. Ordinary account is provisioned by the business gate."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["smoke", "preview"])
    parser.add_argument(
        "action",
        choices=["start", "status", "accounts", "gate", "business", "alerts", "archive", "stop"],
    )
    parser.add_argument(
        "--evidence", type=Path, help="parent directory for private, timestamped gate receipts"
    )
    args = parser.parse_args()
    os.umask(0o077)
    p = Preview(args.mode)
    if args.action == "start":
        p.start()
    else:
        p.load()
    if args.action in ("start", "gate", "business", "alerts", "archive"):
        p.resources(p.owner)
        logs = (args.evidence or p.state.parent / (p.project + "-receipts")) / now()
        logs.mkdir(mode=0o700, parents=True, exist_ok=False)
        print(f"Private gate evidence: {logs}", flush=True)
        (logs / "inventory.json").write_text(json.dumps(p.status(), indent=2))
        if args.action in ("start", "gate", "business"):
            operation = p.backup(logs)
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(ACCEPT / "release_business.py"),
                    "--origin",
                    p.origin,
                    "--state",
                    str(p.state),
                    "--backup-operation",
                    operation,
                    "--evidence",
                    str(logs / "business"),
                ],
                check=True,
                env=p.env,
            )
            (receipt,) = (logs / "business").glob("business-*.jsonl")
            samples = [
                row
                for row in map(json.loads, receipt.read_text().splitlines())
                if row["step"] == "linked_usage"
            ]
            chain = output(
                p.compose
                + [
                    "exec",
                    "-T",
                    "api",
                    "python",
                    "-I",
                    "/app/acceptance/release_contracts.py",
                    "business-chain",
                ],
                input=json.dumps(samples),
                env=p.env,
            )
            (logs / "business-chain.json").write_text(json.dumps(json.loads(chain), indent=2))
        if args.action in ("start", "gate"):
            result = p.compose_out(
                "exec", "-T", "api", "python", "-I", "/app/acceptance/release_contracts.py"
            )
            (logs / "contracts.json").write_text(json.dumps(json.loads(result), indent=2))
            print(result, flush=True)
        if args.action != "business":
            sys.path.insert(0, str(ACCEPT))
            from release_drills import run_drill

            for mode in (
                ("alerts", "archive") if args.action in ("start", "gate") else (args.action,)
            ):
                print(json.dumps(run_drill(p.compose, mode, logs, p.env)), flush=True)
            (logs / "final-inventory.json").write_text(json.dumps(p.status(), indent=2))
        (logs / "result.json").write_text(
            json.dumps(
                {"result": "PASS", "time": now(), "project": p.project, "action": args.action}
            )
        )
        print(f"Local {args.action} passed: {p.origin}/admin/", flush=True)
    else:
        getattr(p, args.action)()


if __name__ == "__main__":
    main()
