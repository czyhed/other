"""Publish, list and withdraw company Skill releases for the enterprise."""

import binascii
from typing import Annotated
from uuid import UUID

from ajazz_workbench.company_skills import signing_key
from ajazz_workbench.contracts.company_skills import CompanySkills, CompanySkillView, release_view
from fastapi import APIRouter, Depends, Request

from ajazz_admin.api.dependencies import DB, Admin, AdminError, AdminRoute, Writer
from ajazz_admin.contracts.company_skills import PublishSkill
from ajazz_admin.repositories import company_skills as releases
from ajazz_admin.services.company_skills import (
    CompanySkillService,
    InvalidSkillPackage,
    SkillNotFound,
    SkillVersionExists,
)

router = APIRouter(
    prefix="/api/admin/skills", tags=["company skills"], route_class=AdminRoute
)


def release_signer():
    try:
        return signing_key()
    except (ValueError, ImportError, binascii.Error):
        raise AdminError(503, "skill_signing_not_configured") from None


@router.get("")
async def admin_skills(admin: Admin, db: DB) -> CompanySkills:
    rows = await releases.list_admin_releases(db, admin.policy.enterprise)
    return CompanySkills(items=[release_view(row) for row in rows])


@router.post("", status_code=201)
async def publish_skill(
    data: PublishSkill,
    request: Request,
    admin: Writer,
    db: DB,
    key: Annotated[object, Depends(release_signer)],
) -> CompanySkillView:
    try:
        release = await CompanySkillService(db).publish(admin.policy.enterprise, data, key)
    except SkillNotFound:
        raise AdminError(404, "not_found") from None
    except InvalidSkillPackage:
        raise AdminError(422, "invalid_skill_package") from None
    except SkillVersionExists:
        raise AdminError(409, "skill_version_exists") from None
    request.state.admin_object = release.id
    return release_view(release)


@router.post("/{id}/withdraw")
async def withdraw_skill(id: UUID, request: Request, admin: Writer, db: DB) -> CompanySkillView:
    try:
        release = await CompanySkillService(db).withdraw(admin.policy.enterprise, id)
    except SkillNotFound:
        raise AdminError(404, "not_found") from None
    request.state.admin_object = release.id
    return release_view(release)
