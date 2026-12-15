"""Project only Magpie's masking editor fields, never its broader Web settings."""

import asyncio
import hashlib
import json
from typing import Annotated

from ajazz_workbench.config import Settings
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ajazz_admin.adapters.magpie_admin import (
    MonitorUnavailable,
    NativeReader,
    save_preferences,
    save_rules,
    via_socket,
    web_read,
)
from ajazz_admin.adapters.monitor_socket import projected

# POST /api/settings replaces preferences, it is NOT a patch. Carry the private
# snapshot of Magpie's settingsapi.Keys and legacy desktop preferences only.
_PREFERENCES = frozenset(
    [
        "theme",
        "accent",
        "colorblind",
        "reduceMotion",
        "noBird",
        "lang",
        "uiFont",
        "codeFont",
        "tray",
        "dock",
        "dockWindow",
        "dockNever",
        "lightweight",
        "gpuRendering",
        "keepAwake",
        "keepAwakeDisplay",
        "noWSLAgents",
        "sessionTerminal",
        "signInLinkOnly",
        "quitNoAsk",
        "restoreOnQuit",
        "name",
        "trayUsages",
        "trayUsage",
        "trayUsageEvery",
        "trayNoLogos",
        "trayAnthropicMark",
        "trayNoBird",
        "trayNoNumber",
        "trayPace",
        "trayNoCost",
        "trayWindows",
        "currency",
        "totalCurrency",
        "trayCurrency",
        "chineseUnits",
        "inUncached",
        "dayStart",
        "timeZone",
        "usageAlert",
        "balanceAlert",
        "resetReminder",
        "turnDoneAlert",
        "maskAlert",
        "proxy",
        "pluginProxy",
        "updateProxy",
        "updateSource",
        "redact",
        "redactPersonal",
        "redactKinds",
        "redactWords",
        "redactWordsAnyCase",
        "redactWordsWhole",
        "redactShape",
        "hideRequestText",
        "noStats",
        "noUsageStats",
        "otel",
        "codexWarmup",
        "claudeWarmup",
        "agyWarmup",
        "codexWarmAt",
        "claudeWarmAt",
        "codexWarmAts",
        "claudeWarmAts",
        "workbuddyCheckin",
        "traeCheckin",
        "minimaxCheckin",
        "qoderCheckin",
        "checkinAt",
        "replyModel",
        "noLoopGuard",
        "claudeLeanPrompt",
        "claudeNoExtraUsage",
        "claudeRegionHold",
        "claudePrintMode",
        "refusalRetries",
        "retryAfterCap",
        "vision",
        "visionEffort",
        "imageGen",
        "videoGen",
        "imageTimeout",
        "imageResolution",
        "classifyTimeout",
        "groupSink",
        "groupFirstToken",
        "groupPatience",
        "searcher",
        "searcherThen",
        "searcherEffort",
        "searchFirst",
        "noUpdatePill",
        "noAutoUpdate",
        "updateEvery",
        "noAutoDownload",
        "autoRestart",
        "updateChannel",
        "claudeWaysOut",
        "cardHide",
    ]
)
_WRITER = asyncio.Lock()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Rule(Strict):
    kind: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,23}$")
    prefix: str | None = Field(default=None, min_length=1, max_length=64)
    regex: str | None = Field(default=None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def single_match(self):
        if bool(self.prefix) == bool(self.regex):
            raise ValueError("Choose one match mode")
        match = self.prefix or self.regex or ""
        if match != match.strip() or not (
            3 <= len(match.encode()) <= 64 if self.prefix else len(match.encode()) <= 300
        ):
            raise ValueError("Invalid rule length")
        return self


class MaskingSettings(Strict):
    revision: str
    words: list[str]
    any_case: bool
    whole: bool
    enabled: bool
    rules: list[Rule]


def _view(raw: dict) -> MaskingSettings:
    if raw.get("web") is not True or not raw.get("version"):
        raise MonitorUnavailable("invalid_response")
    fields = {
        "words": raw.get("redactWords", []),
        "any_case": raw.get("redactWordsAnyCase", False),
        "whole": raw.get("redactWordsWhole", False),
        "enabled": raw.get("redact", False),
        "rules": raw.get("redactRules", []),
    }
    revision = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    try:
        return MaskingSettings(revision=revision, **fields)
    except ValueError:
        raise MonitorUnavailable("invalid_response") from None


class Change(Strict):
    expected_revision: str = Field(pattern="^[0-9a-f]{64}$")


class Terms(Change):
    words: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(max_length=1024)
    any_case: bool
    whole: bool

    @model_validator(mode="after")
    def valid_terms(self):
        if (
            len(set(self.words)) != len(self.words)
            or any(not w.strip() or w != w.strip() or "\x00" in w for w in self.words)
            or sum(len(w.encode()) for w in self.words) > 65536
        ):
            raise ValueError("Invalid masking words")
        return self


class Rules(Change):
    rules: list[Rule] = Field(max_length=32)

    @model_validator(mode="after")
    def unique_rules(self):
        if len({(r.kind, r.prefix, r.regex) for r in self.rules}) != len(self.rules):
            raise ValueError("Duplicate masking rule")
        return self


class Toggle(Change):
    enabled: bool


Edit = Terms | Rules | Toggle


async def _snapshot(cfg: Settings, enterprise: str) -> dict:
    if not isinstance(cfg, NativeReader) and cfg.dingtalk_corp_id != enterprise:
        raise MonitorUnavailable("scope_unverified")
    return await web_read(cfg, enterprise, "settings", {}, 2**20)


async def read(cfg: Settings, enterprise: str) -> MaskingSettings:
    if via_socket(cfg):
        return await projected(cfg, enterprise, "settings", {}, MaskingSettings)
    return _view(await _snapshot(cfg, enterprise))


async def save(cfg: Settings, enterprise: str, change: Edit) -> MaskingSettings:
    if via_socket(cfg):
        return await projected(
            cfg, enterprise, "settings", change.model_dump(exclude_none=True), MaskingSettings
        )
    # All API workers use one dedicated reader process in deployment.
    async with _WRITER:
        raw = await _snapshot(cfg, enterprise)
        before = _view(raw)
        if change.expected_revision != before.revision:
            raise MonitorUnavailable("settings_conflict")
        if isinstance(change, Rules):
            await save_rules(
                cfg, enterprise, [r.model_dump(exclude_none=True) for r in change.rules]
            )
        else:
            payload = {key: raw[key] for key in _PREFERENCES if key in raw}
            if isinstance(change, Terms):
                payload.update(
                    redactWords=change.words,
                    redactWordsAnyCase=change.any_case,
                    redactWordsWhole=change.whole,
                )
            else:
                payload["redact"] = change.enabled
            await save_preferences(cfg, enterprise, payload)
        after = await read(cfg, enterprise)
        expected = before.model_dump(exclude={"revision"}) | change.model_dump(
            exclude={"expected_revision"}
        )
        if after.model_dump(exclude={"revision"}) != expected:
            raise MonitorUnavailable("readback_failed")
        return after
