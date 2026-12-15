"""Checkpoint first-login group selection before applying it to admission."""

from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.repositories.model_access import FirstLoginSelection, ModelAccessRepository
from ajazz_workbench.repositories.roster import (
    complete_first_login_checkpoint,
    read_first_login_checkpoint,
    record_first_login_checkpoint,
)


class FirstLoginModelGroups:
    def __init__(self, session: AsyncSession, ledger: Redis, enterprise: str):
        self.session = session
        self.repository = ModelAccessRepository(ledger)
        self.enterprise = enterprise

    async def prepare(self, employee: UUID, *, initialize: bool) -> FirstLoginSelection | None:
        """Resume saved selections, or select for a new enrollment if permitted.

        Call while holding the roster transaction's employee lock, before its commit.
        """
        # Verification can recur for the same identity; the checkpoint belongs to the employee.
        checkpoint = await read_first_login_checkpoint(self.session, self.enterprise, employee)
        if checkpoint is not None:
            if checkpoint.completed:
                return None
            return FirstLoginSelection(checkpoint.group_id, checkpoint.model_ids)
        if not initialize:
            return None

        selected = await self.repository.first_login_selection(self.enterprise)
        if selected is not None:
            await record_first_login_checkpoint(
                self.session, self.enterprise, employee, selected.group_id, selected.model_ids
            )
        return selected

    async def apply(self, employee: UUID, selected: FirstLoginSelection) -> None:
        """Run after roster commit and before login handoff. Retry a pending selection verbatim."""
        await self.repository.apply_first_login_selection(self.enterprise, employee, selected)
        await complete_first_login_checkpoint(self.session, self.enterprise, employee)
        await self.session.commit()
