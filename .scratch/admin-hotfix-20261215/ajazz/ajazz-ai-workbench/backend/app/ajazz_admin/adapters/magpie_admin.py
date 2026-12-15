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


class NativeReader(Settings):
    """Only the dedicated socket server constructs this type, never API settings."""


WEB_ORIGIN = "http://magpie:3430"


def via_socket(cfg: Settings) -> bool:
    return cfg.app_env == "production" and not isinstance(cfg, NativeReader)


def dedicated_origin(cfg: Settings, enterprise: str) -> str | None:
    if isinstance(cfg, NativeReader):
        return WEB_ORIGIN if enterprise and cfg.magpie_monitor_enterprise_id == enterprise else None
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


async def web_read(
    cfg: Settings, enterprise: str, operation: str, params: dict, max_bytes: int
) -> dict:
    paths = {
        "settings": "/api/settings",
        "usage": "/api/usage",
        "summary": "/api/masking/summary",
        "records": "/api/masking/records",
        "record": "/api/masking/record",
        "sent": "/api/masking/sent",
        "values": "/api/masking/values",
    }
    return await _web(
        cfg, enterprise, paths[operation], params, max_bytes, post=operation == "values"
    )


async def save_preferences(cfg: Settings, enterprise: str, payload: dict) -> None:
    await _web(cfg, enterprise, "/api/settings", payload, 2**20, post=True)


async def save_rules(cfg: Settings, enterprise: str, rules: list[dict]) -> None:
    await _web(cfg, enterprise, "/api/settings/redact-rules", {"rules": rules}, 2**20, post=True)


async def _web(
    cfg: Settings, enterprise: str, path: str, params: dict, max_bytes: int, *, post: bool
) -> dict:
    gateway = dedicated_origin(cfg, enterprise)
    if not gateway or not cfg.magpie_web_key_file:
        raise MonitorUnavailable("scope_unverified")
    if isinstance(cfg, NativeReader):
        origin, port = WEB_ORIGIN, "3430"
    else:
        origin = cfg.magpie_web_origin.rstrip("/")
        match = BARE_LOOPBACK.fullmatch(origin)
        if not match or gateway == origin or not 1024 <= int(match[1]) <= 65535:
            raise MonitorUnavailable("scope_unverified")
        port = match[1]
    try:
        key = read_private_bytes(cfg.magpie_web_key_file, 512).decode("ascii").strip()
        if not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}", key):
            raise MonitorUnavailable("upstream_denied")
        async with (
            asyncio.timeout(4),
            httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                follow_redirects=False,
                cookies={f"magpie_web_{port}": key},
                headers={"Accept-Encoding": "identity"},
            ) as client,
            client.stream(
                "POST" if post else "GET",
                path,
                **({"json": params, "headers": {"Origin": origin}} if post else {"params": params}),
            ) as reply,
        ):
            if reply.status_code == 400 and path == "/api/settings/redact-rules":
                raise MonitorUnavailable("invalid_rule")
            if reply.status_code == 404 and path in ("/api/masking/sent", "/api/masking/values"):
                return {}
            if reply.status_code == 404 and path == "/api/masking/record":
                raise MonitorUnavailable("missing_record")
            if reply.status_code in (401, 403):
                raise MonitorUnavailable("upstream_denied")
            if (
                reply.status_code != 200
                or reply.headers.get("content-encoding", "identity") != "identity"
                or reply.headers.get("content-type", "").split(";")[0].lower() != "application/json"
            ):
                raise MonitorUnavailable("upstream_unavailable")
            raw = bytearray()
            async for chunk in reply.aiter_bytes():
                if len(raw) + len(chunk) > max_bytes:
                    raise MonitorUnavailable("invalid_response")
                raw.extend(chunk)
            return document(bytes(raw), max_bytes=max_bytes)
    except (TimeoutError, httpx.TimeoutException):
        raise MonitorUnavailable("upstream_timeout") from None
    except (httpx.HTTPError, OSError, DeploymentUnavailable, ValueError, TypeError, RecursionError):
        raise MonitorUnavailable("upstream_unavailable") from None


async def usage(cfg: Settings, enterprise: str, period: Period) -> dict:
    origin = dedicated_origin(cfg, enterprise)
    if not origin or period not in {"today", "7d", "30d", "all"}:
        raise MonitorUnavailable("scope_unverified")
    # Magpie includes its session groups in the summary, even when unused here.
    max_bytes = ALL_USAGE_MAX_BYTES if period == "all" else MAX_BYTES
    if isinstance(cfg, NativeReader):
        return await web_read(cfg, enterprise, "usage", {"period": period}, max_bytes)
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
