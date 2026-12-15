"""Short-lived, browser-bound state; claiming and issuing a session are atomic."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError

TTL = 120

_CLAIM = """
local value = redis.call('GET', KEYS[1])
local prefix = 'p:' .. ARGV[1] .. ':'
if not value or string.sub(value, 1, #prefix) ~= prefix then return false end
local claimed = 'c:' .. string.sub(value, 3)
redis.call('SET', KEYS[1], claimed, 'KEEPTTL')
return claimed
"""

_DISCARD = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('DEL', KEYS[1])
"""

_FINISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if not redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3], 'NX') then return -1 end
redis.call('DEL', KEYS[1])
return 1
"""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class Claim:
    started_at: datetime
    value: str


class DingTalkAttempts:
    def __init__(self, cache: Redis, policy_prefix: str, browser: str):
        self.cache = cache
        # Share the existing session hash tag so both keys can be committed by one Redis script.
        self.key = f"{policy_prefix}:dingtalk:{_digest(browser)}"

    async def start(self, started_at: datetime) -> str:
        state = secrets.token_urlsafe(32)
        await self.cache.set(self.key, f"p:{_digest(state)}:{started_at.isoformat()}", ex=TTL)
        return state

    async def claim(self, state: str) -> Claim | None:
        value = await self.cache.eval(_CLAIM, 1, self.key, _digest(state))
        if not isinstance(value, str):
            return None
        started_at = datetime.fromisoformat(value.split(":", 2)[2])
        return Claim(started_at, value)

    async def cancel(self) -> None:
        await self.cache.delete(self.key)

    async def discard(self, claim: Claim) -> bool:
        return bool(await self.cache.eval(_DISCARD, 1, self.key, claim.value))

    async def finish(self, claim: Claim, session_key: str, value: str, ttl: int) -> bool:
        result = await self.cache.eval(_FINISH, 2, self.key, session_key, claim.value, value, ttl)
        if result == -1:
            # A session handle collision is a storage failure, never a prior attempt's success.
            raise RedisError("Cannot allocate admin session")
        return result == 1
