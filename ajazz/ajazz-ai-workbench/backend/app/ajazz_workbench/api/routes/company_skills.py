"""Employee-authorized native package distribution."""

import hashlib
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from redis.asyncio import Redis

from ajazz_workbench import audit_management
from ajazz_workbench.api.routes.workbench_auth import (
    DB,
    ActiveEmployee,
    AuthError,
    AuthRoute,
    Config,
)
from ajazz_workbench.audit import AuditSettings, event, observe, stage
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.contracts.company_skills import (
    CompanySkills,
    SkillSubmissions,
    SubmissionView,
    SubmitSkill,
    release_view,
)
from ajazz_workbench.repositories import company_skills as releases
from ajazz_workbench.skill_submissions import InvalidSkillPackage, list_submissions, submit

workbench_router = APIRouter(
    prefix="/api/workbench/skills", tags=["company skills"], route_class=AuthRoute
)


@workbench_router.get("")
async def employee_skills(employee: ActiveEmployee, settings: Config, db: DB) -> CompanySkills:
    rows = await releases.list_employee_releases(
        db, settings.dingtalk_corp_id, employee.department_id
    )
    return CompanySkills(items=[release_view(row) for row in rows])


@workbench_router.get("/submissions")
async def employee_submissions(
    employee: ActiveEmployee, settings: Config, db: DB
) -> SkillSubmissions:
    rows = await list_submissions(db, settings.dingtalk_corp_id, employee_id=employee.employee_id)
    return SkillSubmissions(items=rows)


@workbench_router.post("/submissions", status_code=201)
async def upload_submission(
    data: SubmitSkill,
    request: Request,
    employee: ActiveEmployee,
    settings: Config,
    db: DB,
    cache: Annotated[Redis, Depends(get_redis_client)],
) -> SubmissionView:
    enterprise = settings.dingtalk_corp_id
    record = None
    if AuditSettings().audit_enabled:
        record = event(
            request,
            enterprise,
            "upload_skill",
            actor=request.state.verified_dingtalk_id,
            role="employee",
            source="dingtalk",
            result="attempt",
            operation_id=uuid4(),
        )
        await stage(cache, record)
    token = audit_management.active_write.set(record)
    try:
        row = await submit(
            db, cache, enterprise, str(employee.employee_id), employee.employee_id, data
        )
        return SubmissionView.model_validate(row)
    except (InvalidSkillPackage, audit_management.AbortedSkillWrite) as exc:
        if record := audit_management.active_write.get():
            await stage(cache, audit_management.outcome(record, "failure"))
        if isinstance(exc, audit_management.AbortedSkillWrite):
            raise AuthError(503, "service_unavailable") from None
        raise AuthError(422, "invalid_skill_package") from None
    finally:
        audit_management.active_write.reset(token)


@workbench_router.get("/{id}/download")
async def download_skill(
    id: UUID,
    request: Request,
    employee: ActiveEmployee,
    settings: Config,
    db: DB,
    cache: Annotated[Redis, Depends(get_redis_client)],
) -> Response:
    release = await releases.find_employee_release(
        db, settings.dingtalk_corp_id, employee.department_id, id
    )
    intact = release is not None and hashlib.sha256(release.content).hexdigest() == release.sha256
    if AuditSettings().audit_enabled:
        await observe(
            cache,
            request,
            settings.dingtalk_corp_id,
            "download_skill",
            actor=request.state.verified_dingtalk_id,
            role="employee",
            source="dingtalk",
            result="success" if intact else "failure",
            resource=release.id if release else None,
        )
    if release is None:
        raise AuthError(404, "not_found")
    if not intact:
        raise AuthError(503, "skill_integrity_failed")
    return Response(
        release.content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{release.skill_name}-{release.version}.zip"',
            "X-Content-SHA256": release.sha256,
            "Cache-Control": "no-store",
        },
    )
