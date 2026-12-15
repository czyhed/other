"""Provision an admin verifier offline, with no password on the command line or disk."""

import hashlib
import re
import secrets
from getpass import getpass

ROUNDS = 600_000
PREFIX = f"pbkdf2_sha256${ROUNDS}$"
FORMAT = re.compile(re.escape(PREFIX) + r"([0-9a-f]{32})\$([0-9a-f]{64})")


def derive(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS)


def provision() -> None:
    password = getpass("New admin password (16–256 characters): ")
    if not 16 <= len(password) <= 256 or password != getpass("Confirm password: "):
        raise SystemExit("Password length or confirmation invalid; no verifier generated.")
    salt = secrets.token_bytes(16)
    print(f"{PREFIX}{salt.hex()}${derive(password, salt).hex()}")


if __name__ == "__main__":
    provision()
