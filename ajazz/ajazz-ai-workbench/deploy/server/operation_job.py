"""Run a provisioned one-shot Compose job and deliver its verified exit status to the API's audit stream."""

import argparse
import json
import re
import subprocess
import sys

JOBS = ("deploy-api", "restart-api", "backup-postgres", "cleanup-postgres")
JOB_STATE = """{
 "project": {{json (index .Config.Labels "com.docker.compose.project")}},
 "oneoff": {{json (index .Config.Labels "com.docker.compose.oneoff")}},
 "enterprise": {{json (index .Config.Labels "io.ajazz.audit.enterprise")}},
 "service": {{json (index .Config.Labels "com.docker.compose.service")}},
 "container": {{json .Id}}, "finished": {{json .State.FinishedAt}},
 "status": {{json .State.Status}}, "exit_code": {{json .State.ExitCode}}
}"""


def docker(*args, data=None):
    # Docker diagnostics can include configuration. Never include them in receipts or logs.
    return subprocess.run(
        ["docker", *args],
        input=data,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def container_id(value):
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("expected one full container ID")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", choices=JOBS)
    mode.add_argument("--replay", type=container_id, metavar="CONTAINER_ID")
    args = parser.parse_args()
    job = args.replay
    if args.run:
        job = container_id(
            docker(
                "compose", "run", "--pull", "never", "--no-deps", "-T", "-d", args.run
            )
        )
        print(f"job={job}", flush=True)
        docker("wait", job)
    # A completed deploy or restart may itself have replaced the receiving API.
    api = container_id(docker("compose", "ps", "-q", "api"))
    project = docker(
        "inspect",
        "--format",
        '{{index .Config.Labels "com.docker.compose.project"}}',
        api,
    )
    receipt = json.loads(docker("inspect", "--format", JOB_STATE, job))
    if (
        not project
        or receipt.pop("project") != project
        or receipt.pop("oneoff") != "True"
        or receipt["service"] not in JOBS
        or receipt["status"] != "exited"
    ):
        raise ValueError("expected a completed job from this project")
    docker(
        "exec",
        "-i",
        api,
        "python",
        "-I",
        "-m",
        "ajazz_workbench.system_operation",
        data=json.dumps(receipt),
    )
    print(f"audit=staged job={job} exit={receipt['exit_code']}")
    return receipt["exit_code"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError):
        sys.exit(
            "Job or audit delivery unconfirmed. Inspect the retained job and replay its ID."
        )
