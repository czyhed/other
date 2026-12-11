"""Render and check compose locally. Never starts containers or contacts a registry."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


PINNED_IMAGE = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}\Z")


def validate_config(config: dict) -> None:
    services = config["services"]
    image = services["magpie"].get("image", "")
    if not PINNED_IMAGE.fullmatch(image):
        raise ValueError("MAGPIE_IMAGE must include a supplied repository and sha256 digest")
    for name, service in services.items():
        if service.get("network_mode") == "host":
            raise ValueError(f"{name}: host network is forbidden")
        if name != "api" and service.get("ports"):
            raise ValueError(f"{name}: published ports are forbidden")
    ports = services["api"].get("ports", [])
    if not ports or any(port.get("host_ip") != "127.0.0.1" for port in ports):
        raise ValueError("API must bind only to IPv4 loopback")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(__file__).with_name(".env"))
    args = parser.parse_args()
    compose = Path(__file__).with_name("compose.yaml")
    try:
        # Capture output: API env files and rendered secrets never reach the terminal.
        result = subprocess.run(
            ["docker", "compose", "--env-file", str(args.env_file.resolve()),
             "-f", str(compose), "config", "--no-env-resolution", "--format", "json"],
            capture_output=True, text=True, check=False,
        )
        if result.returncode:
            print("Compose config failed. Check required env values, file paths and Compose version.",
                  file=sys.stderr)
            return 1
        validate_config(json.loads(result.stdout))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Only our fixed validation errors are safe to display; never show parsed config.
        if type(exc) is ValueError:
            print(str(exc), file=sys.stderr)
        else:
            print("Could not validate local compose configuration.", file=sys.stderr)
        return 1
    print("Compose structure valid: Magpie digest pinned; API loopback; other services private.")
    print("This checks structure only. Complete the private files and runtime acceptance in README.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
