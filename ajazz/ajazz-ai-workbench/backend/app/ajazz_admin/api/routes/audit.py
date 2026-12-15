from typing import Annotated
from uuid import UUID

from ajazz_workbench.audit import AuditSettings, event, stage
from fastapi import APIRouter, Query, Request

from ajazz_admin.api.dependencies import DB, AdminError, AdminRoute, Cache, Superadmin
from ajazz_admin.contracts.usage import CallMetadata
from ajazz_admin.repositories.audit import AuditRepository
from ajazz_admin.repositories.usage import UsageRepository

router = APIRouter(prefix="/api/admin/audit", tags=["platform audit"], route_class=AdminRoute)


def scoped_repository(db, admin):
    enterprise = admin.policy.enterprise
    if not AuditSettings().audit_enabled or not enterprise.strip():
        raise AdminError(503, "audit_unavailable")
    return AuditRepository(db, enterprise)


@router.get("")
async def audit_list(
    request: Request,
    admin: Superadmin,
    cache: Cache,
    db: DB,
    page: Annotated[int, Query(ge=1, le=1000000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    through: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
):
    result = await scoped_repository(db, admin).page(page, page_size, through)
    await stage(
        cache, event(request, admin.policy.enterprise, "audit_list", **admin.audit_identity)
    )
    return {"items": result.rows, "total": result.count, "through": result.watermark}


async def _audit_row(db, admin, record_id):
    if not 0 < record_id <= 2**63 - 1:
        raise AdminError(404, "audit_not_found")
    return await scoped_repository(db, admin).get(record_id)


async def _record_read(cache, request, admin, record_id, result):
    await stage(
        cache,
        event(request, admin.policy.enterprise, "audit_detail", resource=record_id,
              result="failure" if result is None else "success", **admin.audit_identity),
    )


@router.get("/{record_id}")
async def audit_detail(record_id: int, request: Request, admin: Superadmin, cache: Cache, db: DB):
    row = await _audit_row(db, admin, record_id)
    await _record_read(cache, request, admin, record_id, row)
    if row is None:
        raise AdminError(404, "audit_not_found")
    return dict(row)


@router.get("/{record_id}/call", response_model=CallMetadata)
async def audit_call(record_id: int, request: Request, admin: Superadmin, cache: Cache, db: DB):
    row = await _audit_row(db, admin, record_id)
    detail = None
    if row and row.category == "model" and row.request_id and row.detail_json.get("request_id") == row.request_id:
        try:
            request_id = UUID(row.request_id)
        except ValueError:
            pass
        else:
            if str(request_id) == row.request_id:
                detail = await UsageRepository.linked_call(db, admin.policy.enterprise, request_id)
    await _record_read(cache, request, admin, record_id, detail)
    if detail is None:
        raise AdminError(404, "linked_call_not_found")
    return detail
