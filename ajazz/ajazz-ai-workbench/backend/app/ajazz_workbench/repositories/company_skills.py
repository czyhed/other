"""Enterprise-scoped persistence for company Skill releases."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ajazz_workbench.models import CompanySkillRelease


def enterprise_releases(enterprise: str) -> Select[tuple[CompanySkillRelease]]:
    return select(CompanySkillRelease).where(CompanySkillRelease.enterprise_id == enterprise)


async def list_metadata(
    db: AsyncSession, query: Select[tuple[CompanySkillRelease]]
) -> Sequence[CompanySkillRelease]:
    rows = await db.scalars(
        query.options(defer(CompanySkillRelease.content)).order_by(
            CompanySkillRelease.published_at.desc()
        )
    )
    return rows.all()


def _employee_releases(enterprise: str, department_id: UUID) -> Select[tuple[CompanySkillRelease]]:
    return enterprise_releases(enterprise).where(
        CompanySkillRelease.status == "published",
        cast(CompanySkillRelease.department_ids, JSONB).contains([str(department_id)]),
    )


async def list_employee_releases(
    db: AsyncSession, enterprise: str, department_id: UUID
) -> Sequence[CompanySkillRelease]:
    return await list_metadata(db, _employee_releases(enterprise, department_id))


async def find_employee_release(
    db: AsyncSession, enterprise: str, department_id: UUID, release_id: UUID
) -> CompanySkillRelease | None:
    query = _employee_releases(enterprise, department_id)
    return await db.scalar(query.where(CompanySkillRelease.id == release_id))
