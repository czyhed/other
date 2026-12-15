"""Employee-authorized native package distribution."""

import hashlib
from uuid import UUID

from fastapi import APIRouter, Response

from ajazz_workbench.api.routes.workbench_auth import (
    DB,
    ActiveEmployee,
    AuthError,
    AuthRoute,
    Config,
)
from ajazz_workbench.contracts.company_skills import CompanySkills, release_view
from ajazz_workbench.repositories import company_skills as releases

workbench_router = APIRouter(
    prefix="/api/workbench/skills", tags=["company skills"], route_class=AuthRoute
)


@workbench_router.get("")
async def employee_skills(employee: ActiveEmployee, settings: Config, db: DB) -> CompanySkills:
    rows = await releases.list_employee_releases(
        db, settings.dingtalk_corp_id, employee.department_id
    )
    return CompanySkills(items=[release_view(row) for row in rows])


@workbench_router.get("/{id}/download")
async def download_skill(id: UUID, employee: ActiveEmployee, settings: Config, db: DB) -> Response:
    release = await releases.find_employee_release(
        db, settings.dingtalk_corp_id, employee.department_id, id
    )
    if release is None:
        raise AuthError(404, "not_found")
    if hashlib.sha256(release.content).hexdigest() != release.sha256:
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
