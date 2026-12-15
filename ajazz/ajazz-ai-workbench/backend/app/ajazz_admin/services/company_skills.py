"""Serialize review decisions and sign the same package that passed both reviews."""

import base64
import hashlib
from uuid import UUID, uuid4

from ajazz_workbench import audit_management
from ajazz_workbench.company_skills import public_signing_key, signature_payload
from ajazz_workbench.models.company_skill import CompanySkillRelease, CompanySkillSubmission
from ajazz_workbench.skill_submissions import audit_target
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ajazz_admin.repositories import company_skills as releases


class SkillNotFound(Exception):
    pass


class SkillConflict(Exception):
    def __init__(self, code):
        self.code = code


class CompanySkillService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def pending(self, enterprise: str, resource: UUID, *, with_content=False):
        query = select(CompanySkillSubmission).where(
            CompanySkillSubmission.enterprise_id == enterprise,
            CompanySkillSubmission.id == resource,
        )
        if not with_content:
            query = query.options(defer(CompanySkillSubmission.content))
        row = await self.db.scalar(query.with_for_update())
        if row is None:
            raise SkillNotFound
        audit_target(resource)
        if row.status != "pending":
            raise SkillConflict("submission_closed")
        return row

    async def review(self, enterprise, resource, actor, passed, *, security):
        row = await self.pending(enterprise, resource)
        if security:
            row.security_passed, row.security_reviewer = passed, actor
        else:
            row.content_passed, row.content_reviewer = passed, actor
        await audit_management.commit(self.db, row.id, result="success" if passed else "failure")
        return row

    async def reject(self, enterprise, resource, reason):
        row = await self.pending(enterprise, resource)
        row.status, row.rejection_reason, row.content = "rejected", reason, None
        await audit_management.commit(self.db, row.id)
        return row

    async def publish(self, enterprise, resource, department_ids, load_signer):
        row = await self.pending(enterprise, resource, with_content=True)
        if not (row.content_passed and row.security_passed):
            raise SkillConflict("reviews_required")
        found = await releases.find_department_ids(self.db, enterprise, department_ids)
        if found != set(department_ids):
            raise SkillNotFound
        if hashlib.sha256(row.content).hexdigest() != row.sha256:
            raise SkillConflict("skill_integrity_failed")
        signer = load_signer()
        public = public_signing_key(signer)
        release = CompanySkillRelease(
            id=uuid4(),
            enterprise_id=enterprise,
            skill_name=row.skill_name,
            description=row.description,
            version=row.version,
            department_ids=sorted(map(str, found)),
            status="published",
            content=row.content,
            size_bytes=row.size_bytes,
            sha256=row.sha256,
            signing_key_id=public["key_id"],
            public_key=public["public_key"],
            signature="",
        )
        release.signature = base64.b64encode(signer.sign(signature_payload(release))).decode()
        try:
            await releases.insert_release(self.db, release)
        except IntegrityError as exc:
            await self.db.rollback()
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise SkillConflict("skill_version_exists") from None
            raise
        row.status, row.release_id, row.content = "published", release.id, None
        await audit_management.commit(self.db, release.id)
        return row

    async def withdraw(self, enterprise: str, release_id: UUID) -> CompanySkillRelease:
        release = await releases.find_release_for_update(self.db, enterprise, release_id)
        if release is None:
            raise SkillNotFound
        audit_target(release_id)
        release.status = "withdrawn"
        await self.db.execute(
            update(CompanySkillSubmission)
            .where(
                CompanySkillSubmission.enterprise_id == enterprise,
                CompanySkillSubmission.release_id == release.id,
                CompanySkillSubmission.status == "published",
            )
            .values(status="withdrawn")
        )
        await audit_management.commit(self.db, release.id)
        return release
