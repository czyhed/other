"""Read usage and per-call metadata within the authenticated admin's enterprise."""

from functools import partial
from typing import Annotated

from ajazz_workbench.services.usage_events import read_usage_coverage
from fastapi import APIRouter, Depends, Query

from ajazz_admin.api.dependencies import DB, Admin, AdminError, AdminRoute, Cache, Config
from ajazz_admin.contracts.usage import (
    ReconciliationFilter,
    UsageCalls,
    UsageCallsFilter,
    UsageQueryError,
    UsageReconciliation,
    UsageSummary,
    UsageSummaryFilter,
    UsageTrend,
    UsageTrendFilter,
)
from ajazz_admin.services.gateway_overview import read_overview
from ajazz_admin.services.usage import CoverageReader, InvalidUsageWindow, UsageService

router = APIRouter(
    prefix="/api/admin",
    tags=["admin usage"],
    route_class=AdminRoute,
    responses={422: {"model": UsageQueryError, "description": "Invalid query or window"}},
)


def get_usage_coverage_reader(cache: Cache) -> CoverageReader:
    return partial(read_usage_coverage, cache)


def get_usage_service(
    db: DB,
    read_coverage: Annotated[CoverageReader, Depends(get_usage_coverage_reader)],
) -> UsageService:
    return UsageService(db, read_coverage)


Usage = Annotated[UsageService, Depends(get_usage_service)]


@router.get("/usage")
async def admin_usage(
    admin: Admin,
    usage: Usage,
    filters: Annotated[UsageSummaryFilter, Query()],
) -> UsageSummary:
    try:
        return await usage.summary(admin.policy.enterprise, filters)
    except InvalidUsageWindow:
        raise AdminError(422, "invalid_window") from None


@router.get("/usage/trend")
async def admin_usage_trend(
    admin: Admin,
    usage: Usage,
    filters: Annotated[UsageTrendFilter, Query()],
) -> UsageTrend:
    try:
        return await usage.trend(admin.policy.enterprise, filters)
    except InvalidUsageWindow:
        raise AdminError(422, "invalid_window") from None


@router.get("/calls")
async def admin_calls(
    admin: Admin,
    usage: Usage,
    filters: Annotated[UsageCallsFilter, Query()],
) -> UsageCalls:
    try:
        return await usage.calls(admin.policy.enterprise, filters)
    except InvalidUsageWindow:
        raise AdminError(422, "invalid_window") from None


@router.get("/usage/reconciliation")
async def reconcile_usage(
    admin: Admin, usage: Usage, cfg: Config, filters: Annotated[ReconciliationFilter, Query()],
) -> UsageReconciliation:
    enterprise = admin.policy.enterprise
    gateway = await read_overview(cfg, enterprise, "7d")
    return await usage.reconcile(enterprise, filters.model_id, gateway)
