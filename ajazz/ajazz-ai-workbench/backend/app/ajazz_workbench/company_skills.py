"""Native package validation and the canonical immutable release signature."""

import base64
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib
from pathlib import PurePosixPath

import yaml
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_PACKAGE_BYTES = 4 * 1024 * 1024
MAX_EXPANDED_BYTES = 16 * 1024 * 1024
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def inspect_package(content: bytes) -> tuple[str, str]:
    try:
        if len(content) > MAX_PACKAGE_BYTES:
            raise ValueError()
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 256 or sum(e.file_size for e in entries) > MAX_EXPANDED_BYTES:
                raise ValueError()
            seen = set()
            for entry in entries:
                path = PurePosixPath(entry.filename)
                # Reject aliases and Windows paths as well as Unix traversal. Reject
                # links/devices: native extraction must never follow archive links.
                mode = entry.external_attr >> 16
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in entry.filename
                    or ":" in entry.filename
                    or "\x00" in entry.filename
                    or any(part.endswith((".", " ")) for part in path.parts)
                    or entry.filename.casefold() in seen
                    or entry.file_size > MAX_PACKAGE_BYTES
                    or entry.flag_bits & 1
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                ):
                    raise ValueError()
                seen.add(entry.filename.casefold())
            document = archive.read("SKILL.md").decode("utf-8-sig").replace("\r\n", "\n")
            match = re.match(r"\A---\n(.*?)\n---(?:\n|$)", document, re.DOTALL)
            if not match:
                raise ValueError()
            metadata = yaml.safe_load(match[1])
            if not isinstance(metadata, dict):
                raise TypeError()
            name, description = metadata.get("name"), metadata.get("description")
            if (
                not isinstance(name, str)
                or not SKILL_NAME.fullmatch(name)
                or not isinstance(description, str)
                or not description.strip()
                or len(description) > 4096
            ):
                raise ValueError()
            # Read all resources now to check CRC/decompression before persisting.
            for entry in entries:
                archive.read(entry)
            return name, description.strip()
    except (
        ValueError,
        TypeError,
        KeyError,
        UnicodeError,
        zipfile.BadZipFile,
        zlib.error,
        RuntimeError,
        yaml.YAMLError,
    ):
        raise ValueError("invalid_package") from None


class CompanySkillSettings(BaseSettings):
    # Separate dependency avoids coupling company release keys to gateway credentials.
    model_config = SettingsConfigDict(env_prefix="AJAZZ_", extra="ignore")
    company_skill_signing_key: SecretStr | None = None


def signing_key():
    # Delayed import keeps unrelated endpoints available if signing is unconfigured.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    value = CompanySkillSettings().company_skill_signing_key
    if value is None:
        raise ValueError("signing_not_configured")
    return Ed25519PrivateKey.from_private_bytes(
        base64.b64decode(value.get_secret_value(), validate=True)
    )


def public_signing_key(key) -> dict[str, str]:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return {
        "algorithm": "Ed25519",
        "key_id": hashlib.sha256(raw).hexdigest(),
        "public_key": base64.b64encode(raw).decode(),
    }


def signature_payload(release) -> bytes:
    """UTF-8, sorted ASCII JSON, no spaces. Node verifier uses exactly these keys."""
    return json.dumps(
        {
            "department_ids": sorted(release.department_ids),
            "enterprise_id": release.enterprise_id,
            "id": str(release.id),
            "sha256": release.sha256,
            "size_bytes": release.size_bytes,
            "skill_name": release.skill_name,
            "version": release.version,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()
