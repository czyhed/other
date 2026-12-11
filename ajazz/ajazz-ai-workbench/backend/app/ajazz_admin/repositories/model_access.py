import json
import re
from collections.abc import Set as AbstractSet
from uuid import UUID, uuid4

from ajazz_workbench.contracts.model_access import ModelAccessSnapshot
from ajazz_workbench.repositories.model_access import (
    ModelAccessRepository,
    ModelAccessUnavailable,
    access_key,
)
from pydantic import ValidationError

from ajazz_admin.contracts.model_access import ModelAccessTarget, ModelGroup, ModelGroupCreate


class ModelAccessConflict(Exception):
    pass


class ModelGroupConflict(Exception):
    pass


class ModelGroupLimitReached(Exception):
    pass


_MAX_GROUPS = 256
_CREATE_GROUP = """
local groups, deployment, baseline = KEYS[1], KEYS[2], KEYS[3]
local id, name, record, limit, digest = ARGV[1], ARGV[2], ARGV[3], tonumber(ARGV[4]), ARGV[5]
if redis.call('GET',deployment) ~= digest or redis.call('HGET',baseline,'digest') ~= digest then
    return 'unavailable'
end
if redis.call('HEXISTS',groups,id) == 1 or redis.call('HEXISTS',groups,name) == 1 then
    return 'conflict'
end
-- Each group occupies two fields: the record and its unique name index.
if redis.call('HLEN',groups) >= 2 * limit then return 'limit' end
redis.call('HSET',groups,id,record,name,id)
return 'created'
"""


def _groups_key(enterprise: str) -> str:
    return access_key(f"gateway:{enterprise}") + ":groups"


def _parse_group(field: str, value: str) -> ModelGroup:
    try:
        group = ModelGroup.model_validate_json(value)
    except ValidationError:
        raise ModelAccessUnavailable from None
    if field != f"id:{group.id}":
        raise ModelAccessUnavailable
    return group


_CAS = """
local p,access = KEYS[1],KEYS[2]
local digest = redis.call('GET',p..':deployment')
if not digest or redis.call('HGET',access..':baseline','digest') ~= digest then
    return 'unavailable'
end
local current = redis.call('HGET',access,'revision')
if current ~= ARGV[1] then return 'conflict' end
local revision = tonumber(current) + 1
local now = redis.call('TIME')
-- Scripts are isolated but Redis does not roll back writes on command errors.
local audit = redis.pcall('XADD',access..':audit','*','actor',ARGV[4],'target',ARGV[2],
    'action',ARGV[3]=='null' and 'inherit' or 'set','result','saved',
    'revision',revision,'timestamp',now[1])
if type(audit)=='table' and audit.err then return 'unavailable' end
local binding = 'group:'..ARGV[2]
-- Groups are immutable. Admission reads the materialized list just like a custom selection.
if ARGV[5] ~= '' then
    redis.call('HSET',access,'revision',revision,ARGV[2],ARGV[3],binding,ARGV[5])
else
    redis.call('HSET',access,'revision',revision,ARGV[2],ARGV[3])
    redis.call('HDEL',access,binding)
end
return revision
"""


class AdminModelAccessRepository(ModelAccessRepository):
    async def list_groups(self, enterprise: str) -> list[ModelGroup]:
        fields = await self.ledger.hgetall(_groups_key(enterprise))
        groups = [
            _parse_group(key, value) for key, value in fields.items() if key.startswith("id:")
        ]
        return sorted(groups, key=lambda group: group.name.casefold())

    async def get_group(self, enterprise: str, group_id: UUID) -> ModelGroup | None:
        field = f"id:{group_id}"
        value = await self.ledger.hget(_groups_key(enterprise), field)
        return _parse_group(field, value) if value is not None else None

    async def create_group(
        self, enterprise: str, data: ModelGroupCreate, *, deployment_digest: str
    ) -> ModelGroup:
        group = ModelGroup(id=uuid4(), name=data.name, model_ids=sorted(set(data.model_ids)))
        prefix = f"gateway:{enterprise}"
        result = await self.ledger.eval(
            _CREATE_GROUP,
            3,
            _groups_key(enterprise),
            prefix + ":deployment",
            access_key(prefix) + ":baseline",
            f"id:{group.id}",
            f"name:{group.name.casefold()}",
            group.model_dump_json(),
            _MAX_GROUPS,
            deployment_digest,
        )
        if result == "conflict":
            raise ModelGroupConflict
        if result == "limit":
            raise ModelGroupLimitReached
        if result != "created":
            raise ModelAccessUnavailable
        return group

    async def read_snapshot(
        self,
        enterprise: str,
        employee: UUID | None,
        department: UUID | None,
        *,
        deployment_digest: str | None = None,
    ) -> ModelAccessSnapshot:
        snapshot, _ = await self._read(
            enterprise, employee, department, expected_digest=deployment_digest, include_groups=True
        )
        return snapshot

    async def compare_and_set(
        self,
        enterprise: str,
        target: ModelAccessTarget,
        expected_revision: int,
        change: AbstractSet[str] | None,
        actor: str,
        *,
        model_group_id: UUID | None = None,
    ) -> int:
        """Save a roster- and catalog-validated list, or select employee inheritance.

        The revision covers both management edits and effective deployment changes.
        Employee tickets continue to carry the deployment version.
        """
        if target.kind not in {"employee", "department"} or not isinstance(target.id, UUID):
            raise ValueError("invalid model access target")
        if not re.fullmatch(r"[\w.:@-]{1,100}", actor, flags=re.ASCII):
            raise ValueError("invalid model access actor")
        if model_group_id is not None and (not isinstance(model_group_id, UUID) or not change):
            raise ValueError("invalid model group assignment")
        if change is None:
            if target.kind != "employee":
                raise ValueError("only employees can inherit the default model list")
        elif len(change) > 256 or any(
            not isinstance(model, str) or not 1 <= len(model) <= 256 for model in change
        ):
            raise ValueError("invalid model access list")
        prefix = f"gateway:{enterprise}"
        result = await self.ledger.eval(
            _CAS,
            2,
            prefix,
            access_key(prefix),
            str(expected_revision),
            f"{target.kind}:{target.id}",
            json.dumps(None if change is None else sorted(change)),
            actor,
            str(model_group_id or ""),
        )
        if result == "conflict":
            raise ModelAccessConflict()
        if result == "unavailable":
            raise ModelAccessUnavailable()
        return result
