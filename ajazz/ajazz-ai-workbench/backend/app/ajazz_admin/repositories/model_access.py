import json
import re
from collections.abc import Set as AbstractSet
from uuid import UUID, uuid4

from ajazz_workbench import audit_management
from ajazz_workbench.contracts.model_access import (
    EmployeeModelAccessMode,
    ModelAccessSnapshot,
    ModelGroup,
    ModelGroupCreate,
)
from ajazz_workbench.repositories.model_access import (
    FIRST_LOGIN_GROUP,
    FIRST_LOGIN_REVISION,
    FIRST_LOGIN_SNAPSHOT,
    ModelAccessRepository,
    ModelAccessUnavailable,
    access_key,
    first_login_snapshot_id,
    model_groups_key,
    parse_model_group,
)

from ajazz_admin.contracts.model_access import (
    FirstLoginDefault,
    ModelAccessTarget,
)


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
    return model_groups_key(f"gateway:{enterprise}")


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


_SAVE_FIRST_LOGIN_DEFAULT = """
local access, deployment, groups = KEYS[1], KEYS[2], KEYS[3]
local snapshot = ARGV[8]
if snapshot ~= '' then
    local kind = redis.call('TYPE',groups).ok
    if kind ~= 'hash' and kind ~= 'none' then return 'unavailable' end
end
local group_field, revision_field, expected, group, actor, digest =
    ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6]
-- Clearing stops future assignments and is safe even while the gateway is unavailable.
if group ~= '' and (redis.call('GET',deployment) ~= digest or
                    redis.call('HGET',access..':baseline','digest') ~= digest) then
    return 'unavailable'
end
local current = redis.call('HGET',access,revision_field) or '0'
if current ~= expected then return 'conflict' end
local revision = tonumber(current) + 1
local now = redis.call('TIME')
local audit = redis.pcall('XADD',access..':audit','*','actor',actor,'target','first-login-default',
    'action',group=='' and 'clear' or 'set','result','saved','revision',revision,'timestamp',now[1])
if type(audit)=='table' and audit.err then return 'unavailable' end
-- Previous readers resolve the active ID from the group store. The new group list hides this ID.
if snapshot ~= '' then redis.call('HSET',groups,'id:'..group,snapshot) end
redis.call('HSET',access,revision_field,revision,group_field,group,ARGV[7],snapshot)
return revision
"""


class AdminModelAccessRepository(ModelAccessRepository):
    async def first_login_default(self, enterprise: str) -> FirstLoginDefault:
        revision, group_id, group = await self.first_login_default_record(
            enterprise, allow_unavailable_group=True
        )
        return FirstLoginDefault(
            revision=revision, model_group_id=group_id, model_ids=group.model_ids if group else None
        )

    async def save_first_login_default(
        self, enterprise: str, expected_revision: int, actor: str, *, deployment_digest: str,
        group: ModelGroup | None, snapshot: bool,
    ) -> FirstLoginDefault:
        prefix = f"gateway:{enterprise}"
        result = await audit_management.evaluate(self.ledger,
            _SAVE_FIRST_LOGIN_DEFAULT,
            3,
            access_key(prefix),
            prefix + ":deployment",
            _groups_key(enterprise),
            FIRST_LOGIN_GROUP,
            FIRST_LOGIN_REVISION,
            str(expected_revision),
            str(group.id) if group else "",
            actor,
            deployment_digest,
            FIRST_LOGIN_SNAPSHOT,
            group.model_dump_json() if group and snapshot else "", resource=group.id if group else None,
        )
        if result == "conflict":
            raise ModelAccessConflict
        if result == "unavailable":
            raise ModelAccessUnavailable
        return FirstLoginDefault(
            revision=result, model_group_id=group.id if group else None,
            model_ids=group.model_ids if group else None,
        )

    async def list_groups(self, enterprise: str) -> list[ModelGroup]:
        fields = await self.ledger.hgetall(_groups_key(enterprise))
        snapshot = f"id:{first_login_snapshot_id(enterprise)}"
        groups = [
            parse_model_group(key, value)
            for key, value in fields.items()
            if key.startswith("id:") and key != snapshot
        ]
        return sorted(groups, key=lambda group: group.name.casefold())

    async def get_group(self, enterprise: str, group_id: UUID) -> ModelGroup | None:
        field = f"id:{group_id}"
        value = await self.ledger.hget(_groups_key(enterprise), field)
        return parse_model_group(field, value) if value is not None else None

    async def create_group(
        self, enterprise: str, data: ModelGroupCreate, *, deployment_digest: str
    ) -> ModelGroup:
        group = ModelGroup(id=uuid4(), name=data.name, model_ids=sorted(set(data.model_ids)))
        prefix = f"gateway:{enterprise}"
        result = await audit_management.evaluate(self.ledger,
            _CREATE_GROUP,
            3,
            _groups_key(enterprise),
            prefix + ":deployment",
            access_key(prefix) + ":baseline",
            f"id:{group.id}",
            f"name:{group.name.casefold()}",
            group.model_dump_json(),
            _MAX_GROUPS,
            deployment_digest, resource=group.id,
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
        explicit_department_ids: frozenset[UUID] = frozenset(),
        proposed_mode: EmployeeModelAccessMode | None = None,
        has_first_login_selection: bool = False,
    ) -> ModelAccessSnapshot:
        snapshot, _ = await self._read(
            enterprise, employee, department, expected_digest=deployment_digest, include_groups=True,
            explicit_department_ids=explicit_department_ids, proposed_mode=proposed_mode,
            has_first_login_selection=has_first_login_selection,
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
        result = await audit_management.evaluate(self.ledger,
            _CAS,
            2,
            prefix,
            access_key(prefix),
            str(expected_revision),
            f"{target.kind}:{target.id}",
            json.dumps(None if change is None else sorted(change)),
            actor,
            str(model_group_id or ""), resource=target.id,
        )
        if result == "conflict":
            raise ModelAccessConflict()
        if result == "unavailable":
            raise ModelAccessUnavailable()
        return result
