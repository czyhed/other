from typing import Annotated, Literal

from ajazz_workbench.contracts.gateway_governance import (
    GlossaryAction,
    GlossaryReplace,
    GovernanceEvents,
    GovernanceTest,
    PolicyView,
    ProtectionUpdate,
    RedactionUpdate,
    TestView,
)
from ajazz_workbench.repositories.gateway_governance import (
    GovernanceConflict,
    evaluate_policy,
    read_events,
    read_policy,
    update_policy,
)
from fastapi import APIRouter, Query

from ajazz_admin.adapters import magpie_masking, masking_settings
from ajazz_admin.adapters.magpie_admin import MonitorUnavailable
from ajazz_admin.api.dependencies import (
    Admin,
    AdminError,
    AdminRoute,
    Cache,
    Config,
    Superadmin,
    SuperadminWriter,
    Writer,
)
from ajazz_admin.contracts.gateway_overview import Channels, Overview, Window
from ajazz_admin.services.gateway_overview import read_channels, read_overview

router = APIRouter(prefix="/api/admin", tags=["admin monitor"], route_class=AdminRoute)


@router.get("/overview")
async def admin_overview(admin: Admin, cfg: Config, window: Annotated[Window, Query()]) -> Overview:
    return await read_overview(cfg, admin.policy.enterprise, window.period)


@router.get("/gateway/channels")
async def admin_gateway_channels(admin: Admin, cfg: Config) -> Channels:
    return await read_channels(cfg, admin.policy.enterprise)


@router.get("/gateway/masking/summary")
async def admin_masking_summary(
    admin: Admin, cfg: Config, days: Annotated[Literal["7", "30"], Query()] = "7"
) -> magpie_masking.Summary:
    try:
        return await magpie_masking.summary(cfg, admin.policy.enterprise, int(days))
    except MonitorUnavailable:
        raise AdminError(503, "masking_unavailable") from None


MaskingKey = Annotated[str, Query(pattern=magpie_masking.KEY_PATTERN)]
MaskingLabel = Annotated[str, Query(pattern=magpie_masking.LABEL_PATTERN)]


@router.get("/gateway/masking/records")
async def admin_masking_records(
    admin: Admin,
    cfg: Config,
    before: Annotated[str | None, Query(pattern=magpie_masking.KEY_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    agent: MaskingLabel = "",
    provider: MaskingLabel = "",
    kind: MaskingLabel = "",
    by: MaskingLabel = "",
) -> magpie_masking.Records:
    filters = {"before": before, "agent": agent, "provider": provider, "kind": kind, "by": by}
    params = {"limit": limit, **{name: value for name, value in filters.items() if value}}
    try:
        return await magpie_masking.records(cfg, admin.policy.enterprise, params)
    except MonitorUnavailable:
        raise AdminError(503, "masking_unavailable") from None


@router.get("/gateway/masking/record")
async def admin_masking_record(admin: Admin, cfg: Config, key: MaskingKey) -> magpie_masking.Record:
    try:
        return await magpie_masking.record(cfg, admin.policy.enterprise, key)
    except MonitorUnavailable as exc:
        if exc.args == ("missing_record",):
            raise AdminError(404, "masking_record_not_found") from None
        raise AdminError(503, "masking_unavailable") from None


@router.get("/gateway/masking/content")
async def admin_masking_content(
    admin: Superadmin, cfg: Config, key: MaskingKey
) -> magpie_masking.Content:
    try:
        return await magpie_masking.content(cfg, admin.policy.enterprise, key)
    except MonitorUnavailable as exc:
        if exc.args == ("missing_record",):
            raise AdminError(404, "masking_record_not_found") from None
        raise AdminError(503, "masking_unavailable") from None


@router.get("/gateway/masking/settings", response_model_exclude_none=True)
async def admin_masking_settings(
    admin: Superadmin, cfg: Config
) -> masking_settings.MaskingSettings:
    try:
        return await masking_settings.read(cfg, admin.policy.enterprise)
    except MonitorUnavailable:
        raise AdminError(503, "masking_unavailable") from None


@router.put("/gateway/masking/settings", response_model_exclude_none=True)
async def admin_save_masking_settings(
    admin: SuperadminWriter, cfg: Config, change: masking_settings.Edit
) -> masking_settings.MaskingSettings:
    try:
        return await masking_settings.save(cfg, admin.policy.enterprise, change)
    except MonitorUnavailable as exc:
        if str(exc) == "invalid_rule":
            raise AdminError(422, "invalid_masking_rule") from None
        if str(exc) == "settings_conflict":
            raise AdminError(409, "masking_settings_conflict") from None
        raise AdminError(503, "masking_unavailable") from None


@router.get("/gateway/policy")
async def admin_gateway_policy(admin: Admin, cache: Cache) -> PolicyView:
    return PolicyView.of(await read_policy(cache, admin.policy.enterprise))


async def _save(
    admin: Writer,
    cache: Cache,
    change: RedactionUpdate | ProtectionUpdate | GlossaryReplace | GlossaryAction,
) -> PolicyView:
    try:
        saved = await update_policy(cache, admin.policy.enterprise, admin.actor, change)
    except GovernanceConflict:
        raise AdminError(409, "governance_conflict") from None
    except ValueError:
        raise AdminError(422, "invalid_request") from None
    return PolicyView.of(saved)


@router.put("/gateway/policy")
async def admin_gateway_save_policy(
    admin: Writer,
    cache: Cache,
    change: RedactionUpdate | ProtectionUpdate,
) -> PolicyView:
    return await _save(admin, cache, change)


@router.put("/gateway/glossary")
async def admin_gateway_save_glossary(
    admin: Writer,
    cache: Cache,
    change: GlossaryReplace | GlossaryAction,
) -> PolicyView:
    return await _save(admin, cache, change)


@router.post("/gateway/test", response_model_exclude_none=True)
async def admin_gateway_test(admin: Writer, cache: Cache, sample: GovernanceTest) -> TestView:
    try:
        return await evaluate_policy(cache, admin.policy.enterprise, admin.actor, sample)
    except GovernanceConflict:
        raise AdminError(409, "governance_conflict") from None


@router.get("/gateway/governance-events", response_model_exclude_none=True)
async def admin_gateway_events(
    admin: Admin,
    cache: Cache,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> GovernanceEvents:
    return GovernanceEvents(items=await read_events(cache, admin.policy.enterprise, offset, limit))
