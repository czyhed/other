"""Publish immutable company Skill versions and withdraw their availability."""

import base64
import binascii
import hashlib
from uuid import UUID, uuid4

from ajazz_workbench.company_skills import inspect_package, public_signing_key, signature_payload
from ajazz_workbench.models import CompanySkillRelease
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_admin.contracts.company_skills import PublishSkill
from ajazz_admin.repositories import company_skills as releases


class SkillNotFound(Exception):
    """A release or target department is outside the enterprise scope."""


class InvalidSkillPackage(Exception):
    """The upload is not a valid native Skill ZIP."""


class SkillVersionExists(Exception):
    """A published version cannot be replaced, including after withdrawal."""


class CompanySkillService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def publish(self, enterprise: str, data: PublishSkill, signer) -> CompanySkillRelease:
        department_ids = set(data.department_ids)
        found = await releases.find_department_ids(self.db, enterprise, data.department_ids)
        if found != department_ids:
            raise SkillNotFound
        try:
            content = base64.b64decode(data.package_base64, validate=True)
            name, description = inspect_package(content)
        except (ValueError, binascii.Error):
            raise InvalidSkillPackage from None

        public = public_signing_key(signer)
        release = CompanySkillRelease(
            id=uuid4(),
            enterprise_id=enterprise,
            skill_name=name,
            description=description,
            version=data.version,
            department_ids=sorted(map(str, department_ids)),
            status="published",
            content=content,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            signing_key_id=public["key_id"],
            public_key=public["public_key"],
            signature="",
        )
        release.signature = base64.b64encode(signer.sign(signature_payload(release))).decode()
        try:
            await releases.insert_release(self.db, release)
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            raise SkillVersionExists from None
        return release

    async def withdraw(self, enterprise: str, release_id: UUID) -> CompanySkillRelease:
        release = await releases.find_release_for_update(self.db, enterprise, release_id)
        if release is None:
            raise SkillNotFound
        release.status = "withdrawn"
        await self.db.commit()
        return release
