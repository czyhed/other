"""Workbench tickets have immutable contents. Live employee credentials have rolling expiry."""

import hashlib
import json
import secrets

from redis.asyncio import Redis

EMPLOYEE_SESSION_TTL = 1800

# Validate the whole pair before touching either lifetime. Keys contain only digests.
_RENEW_PAIR = """
local grant = redis.call('GET', KEYS[2])
if not grant or cjson.decode(grant).parent ~= KEYS[1] or redis.call('EXISTS', KEYS[1]) == 0 then
    return 0
end
redis.call('EXPIRE', KEYS[2], ARGV[1])
return redis.call('EXPIRE', KEYS[1], ARGV[1])
"""

_ISSUE_INFERENCE = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'EX', ARGV[1]) then
    return redis.error_reply('Ticket could not be issued')
end
return redis.call('EXPIRE', KEYS[1], ARGV[1])
"""


class TicketStore:
    def __init__(self, redis: Redis, corp_id: str):
        self.redis = redis
        self.prefix = "workbench:auth:v1:" + self._digest(corp_id) + ":"

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def key(self, kind: str, handle: str) -> str:
        # Key listings, slow logs and Redis backups must not contain bearer handles.
        return self.prefix + kind + ":" + self._digest(handle)

    async def reserve_state(self, state: str) -> bool:
        return bool(await self.redis.set(self.key("desktop-state", state), "1", nx=True, ex=150))

    async def issue(self, kind: str, fields: dict[str, str], ttl: int) -> str:
        handle = secrets.token_urlsafe(32)
        await self.save_once(kind, handle, fields, ttl)
        return handle

    async def save_once(self, kind: str, handle: str, fields: dict[str, str], ttl: int) -> None:
        if not await self.redis.set(self.key(kind, handle), json.dumps(fields), nx=True, ex=ttl):
            raise RuntimeError("Ticket could not be issued")

    async def renew(self, parent: str, inference_token: str | None = None) -> bool:
        if inference_token is None:
            return bool(await self.redis.expire(parent, EMPLOYEE_SESSION_TTL))
        return bool(
            await self.redis.eval(
                _RENEW_PAIR, 2, parent, self.key("inference", inference_token), EMPLOYEE_SESSION_TTL
            )
        )

    async def issue_inference(
        self, handle: str, version: str, models: dict[str, str]
    ) -> str | None:
        parent = self.key("session", handle)
        token = secrets.token_urlsafe(32)
        grant = json.dumps({"parent": parent, "version": version, "models": models})
        issued = await self.redis.eval(
            _ISSUE_INFERENCE, 2, parent, self.key("inference", token), EMPLOYEE_SESSION_TTL, grant
        )
        return token if issued else None

    async def revoke_session(self, handle: str) -> None:
        await self.redis.delete(self.key("session", handle))

    async def load(self, kind: str, handle: str, *, consume: bool = False) -> dict[str, str] | None:
        key = self.key(kind, handle)
        raw = await (self.redis.getdel(key) if consume else self.redis.get(key))
        return json.loads(raw) if raw is not None else None
