"""Attach outcomes to the transaction that owns the management change."""

from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy.exc import SQLAlchemyError

from ajazz_workbench.audit import ACTIONS, AuditEvent, AuditSettings, event, stage, stream
from ajazz_workbench.models.audit import AuditOutbox

# The route handler owns this context and resets it on every exit (including cancellation).
active_write: ContextVar[AuditEvent | None] = ContextVar("platform_audit_write", default=None)


_CONFIG_EDITS = {"admin_gateway_save_policy", "admin_gateway_save_glossary", "admin_save_masking_settings"}


def config_target(enterprise, action):
    return uuid5(NAMESPACE_URL, f"ajazz/{enterprise}/config/{action}")


async def begin(request, admin):
    action = request.scope["route"].name
    if (
        action not in ACTIONS
        or action in {"audit_list", "audit_detail"}
        or not AuditSettings().audit_enabled
    ):
        return
    record = event(
        request,
        admin.policy.enterprise,
        action,
        **admin.audit_identity,
        result="attempt",
        operation_id=uuid4(),
        resource=config_target(admin.policy.enterprise, action) if action in _CONFIG_EDITS else None,
    )
    cache = request.state.admin_cache
    await stage(cache, record)
    active_write.set(record)


def outcome(record, result, resource=None):
    return record.model_copy(
        update={
            "event_id": uuid4(),
            "result": result,
            "created_at": datetime.now(UTC),
            "resource_id": resource if resource is not None else record.resource_id,
        }
    )


class AbortedSkillWrite(SQLAlchemyError):
    """The database failed before COMMIT. Its outcome is unambiguous."""


async def commit(db, resource, *, result="success"):
    """The business change and its positive outcome commit or roll back together."""
    if record := active_write.get():
        completed = outcome(record, result, resource)
        db.add(
            AuditOutbox(
                event_id=completed.event_id,
                enterprise_id=record.enterprise_id,
                payload=completed.model_dump_json(),
            )
        )
        if ACTIONS[record.action][0] == "skill":
            try:
                await db.flush()
            except SQLAlchemyError:
                await db.rollback()
                raise AbortedSkillWrite from None
    await db.commit()


async def evaluate(redis, script, nkeys, *args, resource=None, record=None):
    """Run a management CAS and stage success in the same Redis script."""
    record = record or active_write.get()
    if record is None:
        return await redis.eval(script, nkeys, *args)
    # Reject a missing write permission or damaged stream before touching business data.
    # The operation's admission event has already created the stream.
    wrapped = (
        """
local stream = table.remove(KEYS)
local payload = table.remove(ARGV)
if redis.call('TYPE',stream).ok ~= 'stream' or
   not redis.acl_check_cmd('XADD',stream,'*','event',payload) then return 'unavailable' end
local function mutate()
"""
        + script
        + """
end
local result = mutate()
if result == 'created' or result == 'ok' or result == 'published' or
   result == 'unchanged' or type(result) == 'number' then
    redis.call('XADD',stream,'*','event',payload)
end
return result
"""
    )
    return await redis.eval(
        wrapped,
        nkeys + 1,
        *args[:nkeys],
        stream(record.enterprise_id),
        *args[nkeys:],
        outcome(record, "success", resource).model_dump_json(),
    )
