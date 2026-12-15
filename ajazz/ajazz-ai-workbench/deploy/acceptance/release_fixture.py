"""Single-worker local preview ASGI entry point. Never load in the release image entry point.

Only the external employee directory and upstream model are replaced. Actual app lifespan,
HTTP handlers, auth/session stores, audit producers and asynchronous projections are retained.
"""

import json
import os
import re
import secrets
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode, urlsplit

TENANT = "audit11-local"
EMPLOYEE = "release-fixture-employee"
MODELS = ["fixture/release-chat", "fixture/release-unpriced"]
VERSION = "release-fixture-1"


def guard():
    env = os.environ
    message = "requires isolated release fixture settings"
    if not (
        env.get("APP_ENV") == "test"
        and env.get("DINGTALK_CORP_ID") == TENANT
        and env.get("ADMIN_ENTERPRISE_ID") == TENANT
        and env.get("ADMIN_SUPERUSER_USERNAME") == "release-super"
        and re.fullmatch(r"https://127\.0\.0\.1:[0-9]+", env.get("ADMIN_ORIGIN", ""))
        and 1024 < urlsplit(env["ADMIN_ORIGIN"]).port <= 65535
    ):
        raise RuntimeError(message)
    for key, scheme, service in [
        ("DATABASE_URL", "postgresql+asyncpg", "postgres"),
        ("REDIS_URL", "redis", "redis"),
    ]:
        addr = urlsplit(env.get(key, ""))
        hosts = {"127.0.0.1", service} if Path("/.dockerenv").is_file() else {"127.0.0.1"}
        if addr.scheme != scheme or addr.hostname not in hosts or addr.query or addr.fragment:
            raise RuntimeError(message)
    if any(
        env.get(k)
        for k in (
            "DINGTALK_APP_KEY",
            "ADMIN_DINGTALK_APP_KEY",
            "PUBLIC_WEB_PROVIDER",
            "GATEWAY_DEPLOYMENT_FILE",
            "MAGPIE_MONITOR_ORIGIN",
            "MAGPIE_WEB_ORIGIN",
        )
    ):
        raise RuntimeError(message)


@contextmanager
def upstream():
    key = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, status=200):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            return secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + key)

        def do_GET(self):
            if not self.authorized() or self.path != "/v1/models":
                return self.reply({}, 404)
            self.reply({"object": "list", "data": [{"id": m, "object": "model"} for m in MODELS]})

        def do_POST(self):
            if not self.authorized() or self.path != "/v1/chat/completions":
                return self.reply({}, 404)
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length < 65536:
                return self.reply({}, 400)
            body = json.loads(self.rfile.read(length))
            if (
                body.get("model") not in MODELS
                or not body.get("messages")
                or body.get("stream") is not False
            ):
                return self.reply({}, 400)
            self.reply(
                {
                    "id": "chatcmpl-local",
                    "created": 0,
                    "object": "chat.completion",
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Fixture reply."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                }
            )

        def log_message(self, *_):
            pass

    # The origin participates in the published policy digest. Keep it stable across
    # API restarts inside its private container, without publishing another host port.
    with ThreadingHTTPServer(("127.0.0.1", 18811), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", key
        finally:
            server.shutdown()
            thread.join()


def build():
    guard()  # Fail closed before importing the app or opening any connections.
    from ajazz_admin.api.routes.company_skills import release_signer
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.dingtalk import ProviderDenied, VerifiedEmployee
    from ajazz_workbench.gateway_deployment import publish
    from ajazz_workbench.main import api, app
    from ajazz_workbench.repositories.roster import ensure_employee
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from starlette.staticfiles import StaticFiles

    origin = os.environ["ADMIN_ORIGIN"]
    fixture_code = secrets.token_urlsafe(32)

    class Directory:
        def authorization_url(self, state):
            return (
                origin
                + "/api/workbench/auth/callback?"
                + urlencode({"state": state, "authCode": fixture_code})
            )

        async def employee_identity(self, code):
            if not secrets.compare_digest(code, fixture_code):
                raise ProviderDenied()
            return VerifiedEmployee(TENANT, EMPLOYEE, "Release fixture employee")

    api.dependency_overrides[auth.get_provider] = Directory
    # Only the final publication step uses this disposable key. Upload and both human
    # review endpoints run through their normal business and audit transactions.
    signer = Ed25519PrivateKey.generate()
    api.dependency_overrides[release_signer] = lambda: lambda: signer
    api.mount(
        "/admin", StaticFiles(directory="/app/admin-site", html=True), name="release-admin-site"
    )
    original = api.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original(application) as state:
            async with state["session_factory"]() as session:
                person, _ = await ensure_employee(
                    session,
                    enterprise_id=TENANT,
                    stable_user_id=EMPLOYEE,
                    name="Release fixture employee",
                )
                await session.commit()
            # Both the admin catalog and employee gateway must see the same published
            # deployment. A test-only employee allowlist has no verifiable admin snapshot.
            with upstream() as (url, key), TemporaryDirectory() as directory:
                key_file = Path(directory) / "gateway.key"
                policy_file = Path(directory) / "policy.json"
                for path in (key_file, policy_file):
                    path.touch(mode=0o600, exist_ok=False)
                key_file.write_text(key)
                policy_file.write_text(
                    json.dumps(
                        {
                            "enterprise_id": TENANT,
                            "version": VERSION,
                            "origin": url,
                            "gateway_key_file": str(key_file),
                            "employee_models": {str(person.employee_id): MODELS},
                            "departments": {
                                str(person.department_id): {
                                    "model_ids": MODELS,
                                    "redaction_version": VERSION,
                                    "mask_literals": ["fixture-mask-marker"],
                                    "call_limit": 10000,
                                }
                            },
                        }
                    )
                )
                settings = get_settings().model_copy(
                    update={"gateway_enabled": True, "gateway_deployment_file": policy_file}
                )
                await publish(settings, state["redis"], actor="local-release-fixture")
                api.dependency_overrides[get_settings] = lambda: settings
                yield state

    api.router.lifespan_context = lifespan
    return app


app = build()
