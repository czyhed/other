"""PostgreSQL account queries scoped by the server's enterprise policy."""

from datetime import datetime
from uuid import UUID

from ajazz_workbench.models.admin_account import AdminAccount
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


class AdminAccountRepository:
    def __init__(self, db: AsyncSession, enterprise: str):
        self.db = db
        self._scope = select(AdminAccount).where(AdminAccount.enterprise_id == enterprise)
        self.enterprise = enterprise

    async def page(self, number: int, size: int) -> tuple[list[AdminAccount], int]:
        total = await self.db.scalar(select(func.count()).select_from(self._scope.subquery()))
        rows = await self.db.scalars(
            self._scope.order_by(AdminAccount.username).offset((number - 1) * size).limit(size)
        )
        return list(rows), total or 0

    def add(self, username: str, verifier: str) -> AdminAccount:
        row = AdminAccount(enterprise_id=self.enterprise, username=username, verifier=verifier)
        self.db.add(row)
        return row

    async def by_id(self, account_id: UUID, *, for_update: bool = False) -> AdminAccount | None:
        query = self._scope.where(AdminAccount.id == account_id)
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(query)

    async def by_username(self, username: str) -> AdminAccount | None:
        return await self.db.scalar(self._scope.where(AdminAccount.username == username))

    async def by_dingtalk(self, stable_user_id: str) -> AdminAccount | None:
        return await self.db.scalar(
            self._scope.where(AdminAccount.stable_user_id == stable_user_id)
        )

    async def time(self) -> datetime:
        # A read of the clock must not flush a pending unique binding outside the write handler.
        with self.db.no_autoflush:
            return (await self.db.execute(select(func.clock_timestamp()))).scalar_one()
