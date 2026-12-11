"""Read only operator-selected, bounded inputs; never consult the inference gateway policy."""

import asyncio
import json
import re
from pathlib import Path

import httpx
from ajazz_workbench.config import Settings
from ajazz_workbench.gateway_deployment import DeploymentUnavailable, read_private_bytes

from ajazz_admin.contracts.gateway_overview import Period

MAX_BYTES = 256 * 1024
ALL_USAGE_MAX_BYTES = 2 * 1024 * 1024
BARE_LOOPBACK = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?")
PUBLIC_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")


def dedicated_origin(cfg: Settings, enterprise: str) -> str | None:
    # These instance-wide aggregates have no tenant filter. Only the operator, never
    # the request, may attest to the dedicated process by binding it to one tenant.
    if (
        cfg.app_env not in {"development", "local", "test"}
        or not enterprise
        or cfg.magpie_monitor_enterprise_id != enterprise
    ):
        return None
    match = BARE_LOOPBACK.fullmatch(cfg.magpie_monitor_origin)
    if not match or not 1024 <= int(match[1]) <= 65535:
        return None
    return cfg.magpie_monitor_origin.rstrip("/")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous document")
    return result


def document(raw: bytes | str, *, max_bytes: int = MAX_BYTES) -> dict:
    if len(raw) > max_bytes:
        raise ValueError("oversized document")
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise TypeError("invalid document")
    return data


class MonitorUnavailable(Exception):
    """Carries only fixed public reason codes, never upstream response/exception text."""


async def usage(cfg: Settings, enterprise: str, period: Period) -> dict:
    origin = dedicated_origin(cfg, enterprise)
    if not origin or period not in {"today", "7d", "30d", "all"}:
        raise MonitorUnavailable("scope_unverified")
    # Magpie includes its session groups in the summary, even when unused here.
    max_bytes = ALL_USAGE_MAX_BYTES if period == "all" else MAX_BYTES
    # Use a direct transport: no proxy environment, cookies, redirect handling,
    # authentication or automatic decompression. Bound the whole read, not just idle time.
    try:
        async with asyncio.timeout(2), httpx.AsyncHTTPTransport(trust_env=False) as transport:
            request = httpx.Request(
                "GET",
                f"{origin}/v1/magpie/usage?period={period}",
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            )
            response = await transport.handle_async_request(request)
            try:
                if response.status_code in (401, 403):
                    raise MonitorUnavailable("upstream_denied")
                if response.status_code != 200:
                    raise MonitorUnavailable("upstream_unavailable")
                if (
                    response.headers.get("content-encoding", "identity") != "identity"
                    or response.headers.get("content-type", "").split(";")[0].lower()
                    != "application/json"
                ):
                    raise MonitorUnavailable("invalid_response")
                raw = bytearray()
                async for chunk in response.aiter_raw():
                    if len(raw) + len(chunk) > max_bytes:
                        raise MonitorUnavailable("invalid_response")
                    raw.extend(chunk)
                return document(bytes(raw), max_bytes=max_bytes)
            finally:
                await response.aclose()
    except (TimeoutError, httpx.TimeoutException):
        raise MonitorUnavailable("upstream_timeout") from None
    except httpx.HTTPError:
        raise MonitorUnavailable("upstream_unavailable") from None
    except (TypeError, ValueError, RecursionError):
        raise MonitorUnavailable("invalid_response") from None


def _models(value):
    return (
        isinstance(value, list)
        and len(value) <= 256
        and all(isinstance(x, str) for x in value)
        and len(set(value)) == len(value)
    )


def channel_models(path: Path | None, public: str) -> tuple[dict[str, list[str]], bool]:
    """Intersect an explicit publication list with unambiguous static provider mappings."""
    if not path or path.name != "providers.json":
        raise ValueError("missing configuration")
    allowed = document(public)
    if (
        not allowed
        or len(allowed) > 256
        or any(
            not PUBLIC_ID.fullmatch(k)
            or not _models(v)
            or not v
            or any(not PUBLIC_ID.fullmatch(m) for m in v)
            for k, v in allowed.items()
        )
    ):
        raise ValueError("invalid allowlist")
    try:
        config = document(read_private_bytes(path, MAX_BYTES))
    except DeploymentUnavailable:
        raise ValueError("invalid private file") from None
    providers = config.get("providers")
    if config.get("noAutoGroups") is not True or not isinstance(providers, list):
        raise ValueError("not a static configuration")
    authoritative = {}
    for item in providers:
        if not isinstance(item, dict) or not isinstance(key := item.get("id"), str):
            raise TypeError("unknown provider")
        if key in authoritative:
            raise ValueError("ambiguous provider")
        models = item.get("models")
        authoritative[key] = (
            set(models) if item.get("listOff") is True and _models(models) else set()
        )
    verified = {k: [m for m in v if m in authoritative.get(k, ())] for k, v in allowed.items()}
    return {k: v for k, v in verified.items() if v}, verified == allowed
