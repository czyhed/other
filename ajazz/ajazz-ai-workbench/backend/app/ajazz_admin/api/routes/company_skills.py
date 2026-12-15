"""Review submissions and manage immutable, department-scoped releases."""

import binascii
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from ajazz_workbench.audit import observe
from ajazz_workbench.company_skills import signing_key
from ajazz_workbench.contracts.company_skills import (
    CompanySkills,
    CompanySkillView,
    SkillSubmissions,
    SubmissionView,
    release_view,
)
from ajazz_workbench.skill_submissions import InvalidSkillPackage, list_submissions, submit
from fastapi import APIRouter, Depends, Request, Response

from ajazz_admin.api.dependencies import DB, Admin, AdminError, AdminRoute, Cache, Writer
from ajazz_admin.contracts.company_skills import (
    AdminSubmitSkill,
    PublishSkill,
    RejectSkill,
    ReviewSkill,
)
from ajazz_admin.repositories import company_skills as releases
from ajazz_admin.services.company_skills import CompanySkillService, SkillConflict, SkillNotFound

router = APIRouter(prefix="/api/admin/skills", tags=["company skills"], route_class=AdminRoute)


@contextmanager
def skill_errors():
    try:
        yield
    except SkillNotFound:
        raise AdminError(404, "not_found") from None
    except SkillConflict as exc:
        raise AdminError(409, exc.code) from None
    except InvalidSkillPackage:
        raise AdminError(422, "invalid_skill_package") from None


def configured_signer():
    try:
        return signing_key()
    except (ValueError, ImportError, binascii.Error):
        raise AdminError(503, "skill_signing_not_configured") from None


def release_signer():
    return configured_signer


@router.get("")
async def admin_skills(admin: Admin, db: DB) -> CompanySkills:
    rows = await releases.list_admin_releases(db, admin.policy.enterprise)
    return CompanySkills(items=[release_view(row) for row in rows])


@router.post("", status_code=201)
async def upload_skill(
    data: AdminSubmitSkill, admin: Writer, db: DB, cache: Cache
) -> SubmissionView:
    with skill_errors():
        return SubmissionView.model_validate(
            await submit(db, cache, admin.policy.enterprise, admin.actor, None, data)
        )


@router.get("/submissions")
async def admin_submissions(admin: Admin, db: DB) -> SkillSubmissions:
    return SkillSubmissions(items=await list_submissions(db, admin.policy.enterprise))


@router.get("/submissions/{id}/package")
async def review_package(
    id: UUID, request: Request, admin: Admin, db: DB, cache: Cache
) -> Response:
    row = await releases.review_package(db, admin.policy.enterprise, id)
    await observe(
        cache,
        request,
        admin.policy.enterprise,
        "download_skill",
        **admin.audit_identity,
        result="success" if row is not None else "failure",
        resource=id if row is not None else None,
    )
    if row is None:
        raise AdminError(404, "not_found")
    return Response(
        row.content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{id}.zip"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "X-Content-SHA256": row.sha256,
        },
    )


@router.post("/submissions/{id}/content-review")
async def review_skill_content(
    id: UUID, data: ReviewSkill, admin: Writer, db: DB
) -> SubmissionView:
    with skill_errors():
        return SubmissionView.model_validate(
            await CompanySkillService(db).review(
                admin.policy.enterprise, id, admin.actor, data.passed, security=False
            )
        )


@router.post("/submissions/{id}/security-review")
async def review_skill_security(
    id: UUID, data: ReviewSkill, admin: Writer, db: DB
) -> SubmissionView:
    with skill_errors():
        return SubmissionView.model_validate(
            await CompanySkillService(db).review(
                admin.policy.enterprise, id, admin.actor, data.passed, security=True
            )
        )


@router.post("/submissions/{id}/reject")
async def reject_skill(id: UUID, data: RejectSkill, admin: Writer, db: DB) -> SubmissionView:
    with skill_errors():
        return SubmissionView.model_validate(
            await CompanySkillService(db).reject(admin.policy.enterprise, id, data.reason)
        )


@router.post("/submissions/{id}/publish")
async def publish_skill(
    id: UUID,
    data: PublishSkill,
    admin: Writer,
    db: DB,
    key: Annotated[object, Depends(release_signer)],
) -> SubmissionView:
    with skill_errors():
        return SubmissionView.model_validate(
            await CompanySkillService(db).publish(
                admin.policy.enterprise, id, data.department_ids, key
            )
        )


@router.post("/{id}/withdraw")
async def withdraw_skill(id: UUID, request: Request, admin: Writer, db: DB) -> CompanySkillView:
    with skill_errors():
        release = await CompanySkillService(db).withdraw(admin.policy.enterprise, id)
    request.state.admin_object = release.id
    return release_view(release)
