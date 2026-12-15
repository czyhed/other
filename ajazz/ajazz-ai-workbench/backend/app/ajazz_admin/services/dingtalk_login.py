"""Exchange a browser-bound consent attempt for a current admin authorization."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal

from ajazz_workbench.dingtalk import ProviderDenied, ProviderUnavailable
from redis.asyncio import Redis

from ajazz_admin.adapters.dingtalk_admin import AdminDingTalkProvider
from ajazz_admin.repositories.dingtalk_attempts import TTL, DingTalkAttempts
from ajazz_admin.services.admin_accounts import AdminAccounts, Authorization

ATTEMPT_TTL = TTL
ScanOutcome = Literal["success", "denied", "expired", "unavailable"]


class ScanError(Exception):
    def __init__(self, outcome: ScanOutcome):
        self.outcome = outcome


@dataclass(frozen=True, repr=False)
class ScanAuthorization:
    account: Authorization
    verified_id: str
    commit_session: Callable[[str, str, int], Awaitable[bool]]


class AdminDingTalk:
    def __init__(self, cache: Redis, prefix: str, browser: str):
        self.attempts = DingTalkAttempts(cache, prefix, browser)

    async def start(self, accounts: AdminAccounts, provider: AdminDingTalkProvider) -> str:
        state = await self.attempts.start(await accounts.authorization_time())
        return provider.authorization_url(state)

    async def cancel(self) -> None:
        await self.attempts.cancel()

    async def exchange(
        self,
        state: str,
        code: str | None,
        provider: AdminDingTalkProvider,
        accounts: AdminAccounts,
    ) -> ScanAuthorization:
        claim = await self.attempts.claim(state)
        if claim is None:
            raise ScanError("expired")
        try:
            if code is None:
                raise ScanError("denied")
            try:
                async with asyncio.timeout(20):
                    identity = await provider.employee_identity(code)
            except ProviderDenied:
                raise ScanError("denied") from None
            except (ProviderUnavailable, TimeoutError):
                raise ScanError("unavailable") from None
            account = await accounts.authenticate_dingtalk(
                identity.enterprise_id, identity.stable_user_id, claim.started_at
            )
            if account is None:
                raise ScanError("denied")
        except ScanError:
            if not await self.attempts.discard(claim):
                raise ScanError("expired") from None
            raise
        return ScanAuthorization(account, identity.stable_user_id, partial(self.attempts.finish, claim))
