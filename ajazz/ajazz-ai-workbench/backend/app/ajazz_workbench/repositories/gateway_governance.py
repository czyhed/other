"""Enterprise governance snapshot and bounded, metadata-only audit trail."""

from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench import audit_management
from ajazz_workbench.contracts.gateway_governance import (
    GlossaryAction,
    GlossaryReplace,
    GovernanceEvent,
    GovernancePolicy,
    GovernanceTest,
    ProtectionUpdate,
    RedactionUpdate,
    TestView,
)
from ajazz_workbench.gateway_governance import apply_text, parse_glossary


class GovernanceUnavailable(RedisError):
    pass


class GovernanceConflict(Exception):
    pass


def policy_key(enterprise_id: str) -> str:
    return f"gateway:{enterprise_id}:governance"


async def _snapshot(redis: Redis, enterprise_id: str) -> tuple[GovernancePolicy, str]:
    try:
        row = await redis.hgetall(policy_key(enterprise_id))
        if not row:
            # A lost Redis key is indistinguishable from a never-configured enterprise.
            return GovernancePolicy.baseline(), ""
        if row.keys() != {"revision", "policy"}:
            raise GovernanceUnavailable
        policy = GovernancePolicy.model_validate_json(row["policy"])
        if not policy.revision or row["revision"] != str(policy.revision):
            raise GovernanceUnavailable
        return policy, row["policy"]
    except (ValueError, RedisError):
        raise GovernanceUnavailable from None


async def read_policy(redis: Redis, enterprise_id: str) -> GovernancePolicy:
    policy, _ = await _snapshot(redis, enterprise_id)
    return policy


# Redis scripts serialize commands but do not roll back earlier writes on failure. Check both
# key types, the exact validated source (not just its revision), and write ACLs before mutation.
_COMMIT = """
local key, events = KEYS[1], KEYS[2]
local expected, source, event, revision, policy = unpack(ARGV)
local kind, history = redis.call('TYPE', key).ok, redis.call('TYPE', events).ok
if (kind ~= 'none' and kind ~= 'hash') or (history ~= 'none' and history ~= 'list') then
    return 'unavailable'
end
if kind == 'hash' then
    if redis.call('HLEN', key) ~= 2 or redis.call('HEXISTS', key, 'revision') == 0
        or redis.call('HEXISTS', key, 'policy') == 0 then return 'unavailable' end
    if redis.call('HGET', key, 'revision') ~= expected then return 'conflict' end
    if redis.call('HGET', key, 'policy') ~= source then return 'unavailable' end
elseif expected ~= '0' then return 'conflict' end
if redis.acl_check_cmd and (
    not redis.acl_check_cmd('LPUSH', events, event) or
    not redis.acl_check_cmd('LTRIM', events, 0, 999) or
    (policy ~= '' and not redis.acl_check_cmd('HSET', key, 'revision', revision, 'policy', policy))
) then return 'unavailable' end
redis.call('LPUSH', events, event)
redis.call('LTRIM', events, 0, 999)
if policy ~= '' then redis.call('HSET', key, 'revision', revision, 'policy', policy) end
return 'ok'
"""


async def _commit(
    redis: Redis,
    enterprise_id: str,
    expected: int,
    source: str,
    event: GovernanceEvent,
    policy: GovernancePolicy | None = None,
) -> None:
    key = policy_key(enterprise_id)
    status = await audit_management.evaluate(redis,
        _COMMIT,
        2,
        key,
        key + ":events",
        expected,
        source,
        event.model_dump_json(exclude_none=True),
        event.revision,
        policy.model_dump_json() if policy else "",
    )
    if status == "conflict":
        raise GovernanceConflict
    if status != "ok":
        raise GovernanceUnavailable


async def update_policy(
    redis: Redis,
    enterprise_id: str,
    actor: str,
    change: RedactionUpdate | ProtectionUpdate | GlossaryReplace | GlossaryAction,
) -> GovernancePolicy:
    current, source = await _snapshot(redis, enterprise_id)
    if current.revision != change.expected_revision:
        raise GovernanceConflict
    if isinstance(change, RedactionUpdate):
        action, patch = "redaction", {"redaction": change.redaction}
    elif isinstance(change, ProtectionUpdate):
        action, patch = "protection", {"protection": change.protection}
    else:
        action = "glossary_" + change.action
        if isinstance(change, GlossaryReplace):
            glossary = parse_glossary(change)
        elif current.glossary is None:
            raise ValueError("No active document")
        elif change.action == "remove":
            glossary = None
        else:
            glossary = current.glossary.model_copy(update={"enabled": change.action == "enable"})
        patch = {"glossary": glossary}
    policy = current.model_copy(update={"revision": current.revision + 1, **patch})
    event = GovernanceEvent(
        action=action,
        actor=UUID(actor),
        revision=policy.revision,
        outcome="saved",
        occurred_at=datetime.now(UTC),
    )
    await _commit(redis, enterprise_id, current.revision, source, event, policy)
    return policy


async def evaluate_policy(
    redis: Redis,
    enterprise_id: str,
    actor: str,
    sample: GovernanceTest,
) -> TestView:
    current, source = await _snapshot(redis, enterprise_id)
    if current.revision != sample.expected_revision:
        raise GovernanceConflict
    result = apply_text(current, sample.field, sample.text)
    event = GovernanceEvent(
        action="test",
        actor=UUID(actor),
        revision=current.revision,
        outcome=result.disposition,
        occurred_at=datetime.now(UTC),
        hit_count=result.hit_count,
    )
    await _commit(redis, enterprise_id, current.revision, source, event)
    return TestView(revision=current.revision, **result.model_dump())


async def read_events(
    redis: Redis, enterprise_id: str, offset: int, limit: int
) -> list[GovernanceEvent]:
    try:
        rows = await redis.lrange(policy_key(enterprise_id) + ":events", offset, offset + limit - 1)
        return [GovernanceEvent.model_validate_json(row) for row in rows]
    except ValueError:
        raise GovernanceUnavailable from None
