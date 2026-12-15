"""Private Magpie projections and the optional typed settings editor, over UDS only."""

import asyncio
from hashlib import sha256
from typing import Literal

import httpx
from ajazz_workbench.config import Settings
from pydantic import BaseModel

from ajazz_admin.adapters.magpie_admin import MonitorUnavailable, document

Operation = Literal["overview", "channels", "summary", "records", "record", "content", "settings"]
MAX_VIEW = 12 * 1024 * 1024


def scope_id(enterprise: str) -> str:
    # The socket's filesystem permissions authenticate the API. This binds the two
    # deployments to the same enterprise even if the wrong volume was mounted.
    return sha256(enterprise.encode()).hexdigest()


async def projected[T: BaseModel](
    cfg: Settings, enterprise: str, operation: Operation, params: dict, model: type[T]
) -> T:
    socket = cfg.magpie_monitor_socket
    if (
        not socket
        or not socket.is_absolute()
        or not enterprise.strip()
        or cfg.magpie_monitor_enterprise_id != enterprise
        or cfg.dingtalk_corp_id != enterprise
    ):
        raise MonitorUnavailable("scope_unverified")
    editing = operation == "settings" and bool(params)
    try:
        async with (
            asyncio.timeout(14 if operation == "content" or editing else 5),
            httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(uds=str(socket), trust_env=False),
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream(
                "PUT" if editing else "GET",
                f"http://reader/{operation}",
                params=None if editing else params,
                json=params if editing else None,
                headers={"X-Monitor-Scope": scope_id(enterprise), "Accept-Encoding": "identity"},
                timeout=13,
            ) as reply,
        ):
            if editing and reply.status_code == 409:
                raise MonitorUnavailable("settings_conflict")
            if editing and reply.status_code == 422:
                raise MonitorUnavailable("invalid_rule")
            if reply.status_code == 403:
                raise MonitorUnavailable("scope_unverified")
            if reply.status_code == 404 and operation in {"record", "content"}:
                raise MonitorUnavailable("missing_record")
            if reply.status_code != 200:
                raise MonitorUnavailable("upstream_unavailable")
            if (
                reply.headers.get("content-type", "").split(";")[0] != "application/json"
                or reply.headers.get("content-encoding", "identity") != "identity"
            ):
                raise MonitorUnavailable("invalid_response")
            data = bytearray()
            async for chunk in reply.aiter_raw():
                if len(data) + len(chunk) > MAX_VIEW:
                    raise MonitorUnavailable("invalid_response")
                data.extend(chunk)
            value = document(bytes(data), max_bytes=MAX_VIEW)
            if any(value.get(k) != params[k] for k in ("key", "period") if k in params):
                raise MonitorUnavailable("invalid_response")
            return model.model_validate(value)
    except (TimeoutError, httpx.TimeoutException):
        raise MonitorUnavailable("upstream_timeout") from None
    except (httpx.HTTPError, OSError):
        raise MonitorUnavailable("upstream_unavailable") from None
    except (ValueError, TypeError, RecursionError):
        raise MonitorUnavailable("invalid_response") from None
