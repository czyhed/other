"""Verify operator configuration reaches only the shared FastAPI container."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

COMPOSE = Path(__file__).resolve().parents[2] / "deploy" / "docker-compose.yml"


@pytest.mark.skipif(shutil.which("docker") is None, reason="Requires Docker Compose CLI, not a daemon")
def test_compose_passes_admin_configuration_only_to_api(tmp_path):
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("")
    admin = {
        "ADMIN_ENTERPRISE_ID": "fixture-corporation",
        "ADMIN_ORIGIN": "https://admin.example.invalid",
        "ADMIN_SUPERUSER_USERNAME": "fixture-administrator",
        "ADMIN_SUPERUSER_PASSWORD_HASH": "scrypt$fixture$literal-dollar-signs",
    }
    environment = {name: os.environ[name] for name in ("PATH", "HOME") if name in os.environ}
    environment.update(admin)
    environment.update(
        DINGTALK_APP_KEY="fixture-app",
        DINGTALK_APP_SECRET="fixture-secret",
        DINGTALK_CORP_ID="fixture-corporation",
        DINGTALK_CALLBACK_URL="https://workbench.example.invalid/api/workbench/auth/callback",
    )
    result = subprocess.run(
        [
            "docker", "compose", "--env-file", str(empty_env), "-f", str(COMPOSE),
            "config", "--format", "json",
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    services = json.loads(result.stdout)["services"]
    api_env = services["api"]["environment"]
    # `config` emits a reusable Compose document, escaping literal `$` as `$$`.
    # Container inspection confirms the runtime receives the original dollars.
    assert {name: value.replace("$$", "$") if isinstance(value := api_env.get(name), str) else value
            for name in admin} == admin
    for name, service in services.items():
        if name != "api":
            assert not set(admin).intersection(service.get("environment", {}))


@pytest.mark.skipif(shutil.which("docker") is None, reason="Requires Docker Compose CLI")
def test_local_projection_is_opt_in_private_and_credential_isolated():
    compose = ["docker", "compose", "--env-file", os.devnull, "-p", "ajazz-audit03-config",
               "-f", str(COMPOSE), "-f", str(COMPOSE.with_name("compose.usage-local.yaml"))]
    env = {"PATH": os.environ["PATH"], "DINGTALK_APP_SECRET": "ambient-canary"}

    def config(*profiles):
        return json.loads(subprocess.check_output(
            [*compose, *profiles, "config", "--format", "json"], env=env, timeout=30,
        ))

    assert "usage-projection" not in config()["services"]
    enabled = config("--profile", "projection")
    services = enabled["services"]
    assert "usage-projection" in services
    worker = services["usage-projection"]
    assert worker["restart"] == "unless-stopped"
    assert worker["scale"] == 1
    worker_cli = ["python", "-m", "ajazz_workbench.usage_projection"]
    heartbeat = "/run/projection/heartbeat"
    assert worker["command"] == [*worker_cli, "--heartbeat", heartbeat]
    assert worker["healthcheck"]["test"] == ["CMD", *worker_cli, "--healthcheck", heartbeat]
    assert set(worker["networks"]) == {"default"}
    assert enabled["networks"]["default"].get("internal", False)
    assert all(not service.get("ports") for service in services.values())
    assert env["DINGTALK_APP_SECRET"] not in json.dumps(enabled)
    assert set(worker["environment"]) == {"DATABASE_URL", "REDIS_URL", "DINGTALK_CORP_ID"}
    assert worker["image"] == services["api"]["image"]
    assert worker["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
