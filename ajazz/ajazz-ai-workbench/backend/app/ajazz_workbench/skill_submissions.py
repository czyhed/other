"""Shared submission intake. Review and distribution use these exact staged bytes."""

import base64
import hashlib
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ajazz_workbench import audit_management
from ajazz_workbench.audit import stage
from ajazz_workbench.company_skills import inspect_package
from ajazz_workbench.contracts.company_skills import SubmitSkill
from ajazz_workbench.models.company_skill import CompanySkillSubmission


class InvalidSkillPackage(Exception):
    pass


def audit_target(resource: UUID):
    if record := audit_management.active_write.get():
        audit_management.active_write.set(record.model_copy(update={"resource_id": resource}))


async def submit(
    db: AsyncSession,
    cache,
    enterprise: str,
    actor: str,
    employee_id: UUID | None,
    data: SubmitSkill,
):
    resource = uuid4()
    audit_target(resource)
    try:
        content = base64.b64decode(data.package_base64, validate=True)
    except ValueError:
        raise InvalidSkillPackage from None
    try:
        name, description = inspect_package(content)
    except ValueError:
        if record := audit_management.active_write.get():
            await stage(
                cache,
                audit_management.outcome(
                    record.model_copy(update={"action": "scan_skill"}), "failure"
                ),
            )
        raise InvalidSkillPackage from None
    if record := audit_management.active_write.get():
        await stage(
            cache,
            audit_management.outcome(record.model_copy(update={"action": "scan_skill"}), "success"),
        )
    row = CompanySkillSubmission(
        id=resource,
        enterprise_id=enterprise,
        submitter=actor,
        employee_id=employee_id,
        skill_name=name,
        description=description,
        version=data.version,
        content=content,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    db.add(row)
    await audit_management.commit(db, resource)
    return row


async def list_submissions(db: AsyncSession, enterprise: str, *, employee_id: UUID | None = None):
    query = select(CompanySkillSubmission).where(CompanySkillSubmission.enterprise_id == enterprise)
    if employee_id is not None:
        query = query.where(CompanySkillSubmission.employee_id == employee_id)
    return (
        await db.scalars(
            query.options(defer(CompanySkillSubmission.content)).order_by(
                CompanySkillSubmission.submitted_at.desc(), CompanySkillSubmission.id.desc()
            )
        )
    ).all()
