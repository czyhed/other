"""Host-side Compose check for the local operations runbook. No Docker daemon required."""

import json
import os
import subprocess
from pathlib import Path


def test_job_definitions_are_opt_in_and_share_only_the_rehearsal_volume():
    deploy = Path(__file__).resolve().parents[1]
    command = ["docker", "compose", "--env-file", os.devnull, "-p", "ajazz-audit05"]
    for name in (
        "docker-compose.yml",
        "compose.usage-local.yaml",
        "compose.audit-local.yaml",
        "compose.operations-local.yaml",
    ):
        command.extend(["-f", str(deploy / name)])

    def config(*profiles):
        return json.loads(
            subprocess.check_output(
                [*command, *profiles, "config", "--format", "json"],
                env={k: os.environ[k] for k in ("HOME", "PATH")},
            )
        )

    active = config("--profile", "audit")["services"]
    jobs = {"deploy-api", "restart-api", "backup-postgres", "cleanup-postgres"}
    assert jobs.isdisjoint(active)
    stack = config("--profile", "audit", "--profile", "operations")
    assert stack["networks"]["default"]["internal"]
    assert all(not service.get("ports") for service in stack["services"].values())
    enterprise = active["api"]["environment"]["ADMIN_ENTERPRISE_ID"]
    assert enterprise == active["audit-projection"]["environment"]["DINGTALK_CORP_ID"]
    for name in jobs:
        job = stack["services"][name]
        assert job["labels"]["io.ajazz.audit.enterprise"] == enterprise
        assert [(v["type"], v["source"]) for v in job["volumes"]] == [
            ("volume", "operation_rehearsal")
        ]
    assert stack["services"]["restart-api"]["pid"] == "service:operation-probe"
