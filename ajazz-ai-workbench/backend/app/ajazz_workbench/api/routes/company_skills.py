"""Admin publication and employee-authorized native package distribution."""

import base64
import binascii
import hashlib
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from ajazz_workbench.api.routes.admin_auth import Admin, AdminError, AdminRoute, Writer
from ajazz_workbench.api.routes.workbench_auth import (
    DB,
    ActiveEmployee,
    AuthError,
    AuthRoute,
    Config,
)
from ajazz_workbench.company_skills import (
    inspect_package,
    public_signing_key,
    signature_payload,
    signing_key,
)
from ajazz_workbench.contracts.company_skills import CompanySkills, CompanySkillView, PublishSkill
from ajazz_workbench.models import CompanySkillRelease, Department

admin_router = APIRouter(
    prefix="/api/admin/skills", tags=["company skills"], route_class=AdminRoute
)
workbench_router = APIRouter(
    prefix="/api/workbench/skills", tags=["company skills"], route_class=AuthRoute
)


def release_view(row: CompanySkillRelease) -> CompanySkillView:
    view = CompanySkillView.model_validate(row)
    view.download_url = f"/api/workbench/skills/{row.id}/download"
    return view


def release_signer():
    try:
        return signing_key()
    except (ValueError, ImportError, binascii.Error):
        raise AdminError(503, "skill_signing_not_configured") from None


@admin_router.get("")
async def admin_skills(admin: Admin, db: DB) -> CompanySkills:
    rows = (
        await db.scalars(
            select(CompanySkillRelease)
            .options(defer(CompanySkillRelease.content))
            .where(CompanySkillRelease.enterprise_id == admin.policy.enterprise)
            .order_by(CompanySkillRelease.published_at.desc())
        )
    ).all()
    return CompanySkills(items=[release_view(row) for row in rows])


@admin_router.post("", status_code=201)
async def publish_skill(
    data: PublishSkill,
    request: Request,
    admin: Writer,
    db: DB,
    key: Annotated[object, Depends(release_signer)],
) -> CompanySkillView:
    enterprise = admin.policy.enterprise
    departments = sorted({str(id) for id in data.department_ids})
    found = (
        await db.scalars(
            select(Department.id).where(
                Department.enterprise_id == enterprise, Department.id.in_(data.department_ids)
            )
        )
    ).all()
    if set(map(str, found)) != set(departments):
        raise AdminError(404, "not_found")
    try:
        content = base64.b64decode(data.package_base64, validate=True)
        name, description = inspect_package(content)
    except (ValueError, binascii.Error):
        raise AdminError(422, "invalid_skill_package") from None
    public = public_signing_key(key)
    release = CompanySkillRelease(
        id=uuid4(),
        enterprise_id=enterprise,
        skill_name=name,
        description=description,
        version=data.version,
        department_ids=departments,
        status="published",
        content=content,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        signing_key_id=public["key_id"],
        public_key=public["public_key"],
        signature="",
    )
    release.signature = base64.b64encode(key.sign(signature_payload(release))).decode()
    db.add(release)
    try:
        await db.flush()
        view = release_view(release)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # A version can never be replaced, including after withdrawal or retries.
        raise AdminError(409, "skill_version_exists") from None
    request.state.admin_object = release.id
    return view


@admin_router.post("/{id}/withdraw")
async def withdraw_skill(id: UUID, request: Request, admin: Writer, db: DB) -> CompanySkillView:
    release = await db.scalar(
        select(CompanySkillRelease)
        .where(
            CompanySkillRelease.id == id,
            CompanySkillRelease.enterprise_id == admin.policy.enterprise,
        )
        .with_for_update()
    )
    if release is None:
        raise AdminError(404, "not_found")
    release.status = "withdrawn"
    view = release_view(release)
    await db.commit()
    request.state.admin_object = release.id
    return view


def authorized_releases(enterprise: str, department_id: UUID):
    return select(CompanySkillRelease).where(
        CompanySkillRelease.enterprise_id == enterprise,
        CompanySkillRelease.status == "published",
        cast(CompanySkillRelease.department_ids, JSONB).contains([str(department_id)]),
    )


@workbench_router.get("")
async def employee_skills(employee: ActiveEmployee, settings: Config, db: DB) -> CompanySkills:
    query = authorized_releases(settings.dingtalk_corp_id, employee.department_id)
    rows = await db.scalars(
        query.options(defer(CompanySkillRelease.content)).order_by(
            CompanySkillRelease.published_at.desc()
        )
    )
    return CompanySkills(items=[release_view(row) for row in rows])


@workbench_router.get("/{id}/download")
async def download_skill(id: UUID, employee: ActiveEmployee, settings: Config, db: DB) -> Response:
    query = authorized_releases(settings.dingtalk_corp_id, employee.department_id)
    release = await db.scalar(query.where(CompanySkillRelease.id == id))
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
