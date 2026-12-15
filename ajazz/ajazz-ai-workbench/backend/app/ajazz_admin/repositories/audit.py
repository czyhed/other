from collections.abc import Sequence
from dataclasses import dataclass

from ajazz_workbench.models.audit import AuditLog
from sqlalchemy import RowMapping, func, select
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class AuditPage:
    rows: Sequence[RowMapping]
    count: int
    watermark: int


class AuditRepository:
    def __init__(self, db: AsyncSession, enterprise: str):
        self.db = db
        self.scope = AuditLog.detail_json["enterprise_id"].astext == enterprise

    async def page(self, page: int, page_size: int, through: int | None) -> AuditPage:
        if through is None:
            through = await self.db.scalar(select(func.max(AuditLog.id)).where(self.scope)) or 0
        where = (self.scope, AuditLog.id <= through)
        total = (
            await self.db.execute(select(func.count()).select_from(AuditLog).where(*where))
        ).scalar_one()
        rows = await self.db.execute(
            select(AuditLog.__table__)
            .where(*where)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return AuditPage(rows.mappings().all(), total, through)

    async def get(self, record_id: int):
        query = select(AuditLog.__table__).where(self.scope, AuditLog.id == record_id)
        return (await self.db.execute(query)).mappings().first()
