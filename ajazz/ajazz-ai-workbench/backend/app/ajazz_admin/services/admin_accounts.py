"""Authorize ordinary admins against the current enterprise account generation."""

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ajazz_workbench import audit_management
from ajazz_workbench.models.admin_account import AdminAccount
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_admin.provision import FORMAT, PREFIX, derive
from ajazz_admin.repositories.admin_accounts import AdminAccountRepository


class AccountError(Exception):
    def __init__(self, code: str):
        self.code = code


@dataclass(frozen=True)
class AccountDetails:
    id: UUID
    username: str
    enabled: bool
    dingtalk_bound: bool
    generation: int


def _details(row: AdminAccount) -> AccountDetails:
    return AccountDetails(
        row.id, row.username, row.enabled, row.stable_user_id is not None, row.generation
    )


@dataclass(frozen=True)
class Authorization:
    account_id: UUID
    generation: int


@dataclass(frozen=True)
class SetEnabled:
    enabled: bool


@dataclass(frozen=True, repr=False)
class ResetCredential:
    secret: str


@dataclass(frozen=True, repr=False)
class SetDingTalkBinding:
    stable_user_id: str | None


async def matches(secret: str, salt: bytes, expected: bytes) -> bool:
    candidate = await asyncio.to_thread(derive, secret, salt)
    return secrets.compare_digest(candidate, expected)


async def _encode(secret: str) -> str:
    salt = secrets.token_bytes(16)
    verifier = await asyncio.to_thread(derive, secret, salt)
    return f"{PREFIX}{salt.hex()}${verifier.hex()}"


class AdminAccounts:
    def __init__(self, db: AsyncSession, enterprise: str):
        self.db = db
        self.repo = AdminAccountRepository(db, enterprise)

    async def page(self, number: int, size: int) -> tuple[list[AccountDetails], int]:
        rows, total = await self.repo.page(number, size)
        return [_details(row) for row in rows], total

    async def _commit(self, row: AdminAccount) -> AccountDetails:
        try:
            await self.db.flush()
            result = _details(row)
            await audit_management.commit(self.db, row.id)
        except IntegrityError as exc:
            await self.db.rollback()
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise AccountError("account_conflict") from None
            raise
        return result

    async def create(self, username: str, secret: str, reserved_username: str) -> AccountDetails:
        if username == reserved_username.lower():
            raise AccountError("account_conflict")
        row = self.repo.add(username, await _encode(secret))
        return await self._commit(row)

    async def change(
        self,
        account_id: UUID,
        expected_generation: int,
        change: SetEnabled | ResetCredential | SetDingTalkBinding,
        *,
        on_target: Callable[[UUID], None],
    ) -> AccountDetails:
        verifier = await _encode(change.secret) if isinstance(change, ResetCredential) else None
        row = await self.repo.by_id(account_id, for_update=True)
        if row is None:
            raise AccountError("account_not_found")
        on_target(row.id)
        if row.generation != expected_generation:
            raise AccountError("stale_generation")
        if isinstance(change, SetEnabled):
            changed = row.enabled != change.enabled
            row.enabled = change.enabled
        elif isinstance(change, SetDingTalkBinding):
            changed = row.stable_user_id != change.stable_user_id
            row.stable_user_id = change.stable_user_id
        else:
            assert verifier is not None
            row.verifier = verifier
            changed = True
        if changed:
            row.generation += 1
            row.changed_at = await self.repo.time()
        return await self._commit(row)

    async def authenticate(
        self, username: str, secret: str, dummy_salt: bytes, dummy_verifier: bytes
    ) -> Authorization | None:
        row = await self.repo.by_username(username)
        verifier = FORMAT.fullmatch(row.verifier) if row else None
        # Unknown, disabled and invalid-credential attempts each perform one PBKDF2 derivation.
        if verifier is not None:
            salt, expected = bytes.fromhex(verifier[1]), bytes.fromhex(verifier[2])
        else:
            salt, expected = dummy_salt, dummy_verifier
        valid = await matches(secret, salt, expected)
        if not (row is not None and row.enabled and verifier is not None and valid):
            return None
        return Authorization(row.id, row.generation)

    async def authorization_time(self) -> datetime:
        return await self.repo.time()

    async def authenticate_dingtalk(
        self, enterprise: str, stable_user_id: str, started_at: datetime
    ) -> Authorization | None:
        if enterprise != self.repo.enterprise:
            return None
        row = await self.repo.by_dingtalk(stable_user_id)
        # A changed authorization requires a new scan, even after disable/re-enable or rebind.
        if row is None or not row.enabled or row.changed_at > started_at:
            return None
        return Authorization(row.id, row.generation)

    async def is_current(self, authorization: Authorization) -> bool:
        row = await self.repo.by_id(authorization.account_id)
        return row is not None and row.enabled and row.generation == authorization.generation
