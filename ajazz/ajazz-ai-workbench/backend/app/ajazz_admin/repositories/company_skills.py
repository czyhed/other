from collections.abc import Sequence
from uuid import UUID

from ajazz_workbench.models import CompanySkillRelease, Department
from ajazz_workbench.repositories.company_skills import enterprise_releases, list_metadata
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def find_department_ids(
    db: AsyncSession, enterprise: str, department_ids: list[UUID]
) -> set[UUID]:
    return set(
        await db.scalars(
            select(Department.id).where(
                Department.enterprise_id == enterprise, Department.id.in_(department_ids)
            )
        )
    )


async def insert_release(db: AsyncSession, release: CompanySkillRelease) -> None:
    db.add(release)
    await db.flush()


async def find_release_for_update(
    db: AsyncSession, enterprise: str, release_id: UUID
) -> CompanySkillRelease | None:
    return await db.scalar(
        enterprise_releases(enterprise)
        .where(CompanySkillRelease.id == release_id)
        .with_for_update()
    )


async def list_admin_releases(db: AsyncSession, enterprise: str) -> Sequence[CompanySkillRelease]:
    return await list_metadata(db, enterprise_releases(enterprise))
