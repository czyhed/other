"""Host-side config check. Requires Compose 2.24.4+, uses no daemon or credentials."""

import json
import os
import subprocess
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]


def test_local_monitor_observes_the_workers_scope_on_a_private_network():
    compose = ["docker", "compose", "--env-file", os.devnull, "-p", "ajazz-audit09-config"]
    for name in [
        "docker-compose.yml",
        "compose.usage-local.yaml",
        "compose.audit-local.yaml",
        "compose.alerts-local.yaml",
    ]:
        compose.extend(["-f", str(DEPLOY / name)])
    clean = {k: os.environ[k] for k in ("PATH", "HOME")}

    def config(*options):
        return json.loads(
            subprocess.check_output([*compose, *options, "config", "--format", "json"], env=clean)
        )

    assert "projection-alerts" not in config()["services"]
    stack = config("--profile", "projection", "--profile", "audit", "--profile", "alerts")
    services = stack["services"]
    assert stack["networks"]["default"]["internal"]
    assert all(not s.get("ports") for s in services.values())
    assert services["projection-alerts"]["network_mode"] == "service:alert-receiver"
    observer = services["projection-alerts"]
    assert observer["depends_on"].keys() >= {"usage-projection", "audit-projection"}
    for role in ("usage-projection", "audit-projection", "api"):
        peer = services[role]
        assert (
            peer["environment"]["DINGTALK_CORP_ID"] == observer["environment"]["DINGTALK_CORP_ID"]
        )
        assert peer["image"] == observer["image"] == services["alert-receiver"]["image"]
        assert "ajazz_workbench.projection_signals" in peer["command"]
        assert any(v["source"] == "projection_signals" for v in peer["volumes"])
    assert any(v["source"] == "projection_signals" and v["read_only"] for v in observer["volumes"])
    assert "DATABASE_URL" not in observer["environment"]
