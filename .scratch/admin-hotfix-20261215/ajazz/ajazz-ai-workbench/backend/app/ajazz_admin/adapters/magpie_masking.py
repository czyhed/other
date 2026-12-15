"""Keep Magpie masking metadata separate from request-scoped superadmin content."""

import re
from typing import Annotated, Literal

from ajazz_workbench.config import Settings
from pydantic import BaseModel, ConfigDict, Field

from ajazz_admin.adapters.magpie_admin import (
    MonitorUnavailable,
    channel_models,
    via_socket,
    web_read,
)
from ajazz_admin.adapters.monitor_socket import projected

_LIMIT = 4 * 1024 * 1024
Count = Annotated[int, Field(ge=0, le=2**53 - 1)]
LABEL_PATTERN = r"^[\w .:/+-]{0,128}$"
KEY_PATTERN = r"^[1-9][0-9]{0,18}$"
Label = Annotated[str, Field(pattern=LABEL_PATTERN)]
Stamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT[0-9:.+Z-]{8,32}$")]


class _Metadata(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)


class Day(_Metadata):
    day: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    n: Count
    requests: Count
    distinct: Count


class Share(_Metadata):
    name: Label
    n: Count


class Checked(_Metadata):
    name: Label
    looked: Count
    masked: Count
    whole: Count = 0


class Seen(_Metadata):
    kind: Label
    by: Label
    n: Count
    requests: Count
    last: Stamp


class Summary(_Metadata):
    days: list[Day]
    n: Count
    requests: Count
    distinct: Count
    agents: list[Share]
    providers: list[Share]
    kinds: list[Share]
    by: dict[Label, Count]
    checked: list[Checked]
    values: list[Seen]
    restored: None = None


class Value(_Metadata):
    kind: Label
    by: Label
    n: Count
    back: Count | None = None
    placeholder: str = Field(pattern=r"^\{\{[A-Z0-9_]{1,32}_[a-z2-7]{8}\}\}$")
    warned: bool = False


class Record(_Metadata):
    key: str = Field(pattern=KEY_PATTERN)
    t: Stamp
    agent: Label = ""
    provider: Label = ""
    model: Label = ""
    n: Count
    blocked: bool = False
    took: float | None = None
    values: list[Value] = Field(default_factory=list)


class Records(_Metadata):
    records: list[Record]
    more: bool


def _record(row: dict, public: dict[str, list[str]]) -> Record:
    back = row.get("back", {})
    values = [
        {
            "kind": v["k"],
            "by": v["b"],
            "n": v["n"],
            "placeholder": v["p"],
            "back": back.get(v["p"]),
            "warned": v.get("a") == "warn",
        }
        for v in row.get("values") or []
    ]
    took = row.get("took")
    if took is not None and (type(took) is not int or not 0 <= took < 2**53):
        raise ValueError("invalid duration")
    result = Record.model_validate(
        {**row, "values": values, "took": took / 1000 if took is not None else None}
    )
    if result.provider and result.provider not in public:
        raise MonitorUnavailable("scope_unverified")
    if result.model not in public.get(result.provider, []):
        result.model = ""
    return result


async def _get(
    cfg: Settings,
    enterprise: str,
    operation: Literal["summary", "records", "record", "sent", "values"],
    params: dict,
) -> tuple[dict, dict[str, list[str]]]:
    try:
        public, verified = channel_models(
            cfg.magpie_monitor_providers_file, cfg.magpie_monitor_public_models
        )
    except (ValueError, TypeError, OSError, RecursionError):
        raise MonitorUnavailable("mapping_unavailable") from None
    if not verified:
        raise MonitorUnavailable("scope_unverified")
    return await web_read(cfg, enterprise, operation, params, _LIMIT), public


async def summary(cfg: Settings, enterprise: str, days: int) -> Summary:
    if via_socket(cfg):
        return await projected(cfg, enterprise, "summary", {"days": days}, Summary)
    data, public = await _get(cfg, enterprise, "summary", {"days": days})
    try:
        # Empty Go slices can serialize as null. A missing required field is a contract error.
        for field in ("agents", "providers", "kinds", "checked", "values"):
            if data[field] is None:
                data[field] = []
        result = Summary.model_validate(data)
        if not result.days or any(
            item.name and item.name not in public for item in result.providers
        ):
            raise MonitorUnavailable("scope_unverified")
        return result
    except (KeyError, TypeError, ValueError):
        raise MonitorUnavailable("invalid_response") from None


async def records(cfg: Settings, enterprise: str, params: dict) -> Records:
    if via_socket(cfg):
        return await projected(cfg, enterprise, "records", params, Records)
    data, public = await _get(cfg, enterprise, "records", params)
    try:
        rows = data["records"]
        if not isinstance(rows, list) or len(rows) > params["limit"]:
            raise ValueError("invalid page")
        return Records(records=[_record(row, public) for row in rows], more=data["more"])
    except (AttributeError, KeyError, TypeError, ValueError):
        raise MonitorUnavailable("invalid_response") from None


async def record(cfg: Settings, enterprise: str, key: str) -> Record:
    if via_socket(cfg):
        return await projected(cfg, enterprise, "record", {"key": key}, Record)
    data, public = await _get(cfg, enterprise, "record", {"key": key})
    try:
        result = _record(data, public)
        if result.key != key:
            raise ValueError("record key mismatch")
        return result
    except (AttributeError, KeyError, TypeError, ValueError):
        raise MonitorUnavailable("invalid_response") from None


class Content(_Metadata):
    key: str = Field(pattern=KEY_PATTERN)
    body: str | None = None
    values: dict[str, str] = Field(default_factory=dict)


async def content(cfg: Settings, enterprise: str, key: str) -> Content:
    if via_socket(cfg):
        return await projected(cfg, enterprise, "content", {"key": key}, Content)
    selected = await record(cfg, enterprise, key)
    if selected.blocked:
        return Content(key=key)
    sent, _ = await _get(cfg, enterprise, "sent", {"key": key})
    body = sent.get("body")
    if not isinstance(body, str) or not body:
        return Content(key=key)
    # Only resolve markers from this verified record. Never accept a client-supplied list.
    allowed = {value.placeholder for value in selected.values if not value.warned}
    markers = sorted(allowed.intersection(re.findall(r"\{\{[A-Z0-9_]{1,32}_[a-z2-7]{8}\}\}", body)))
    result = Content(key=key, body=body)
    if not markers:
        return result
    try:
        batch, _ = await _get(cfg, enterprise, "values", {"ps": markers[:2000]})
    except MonitorUnavailable:
        return result
    values = batch.get("values")
    if isinstance(values, dict):
        result.values = {p: values[p] for p in markers[:2000] if isinstance(values.get(p), str)}
    return result
