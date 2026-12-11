from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class ModelAccessSnapshot:
    revision: int
    enterprise_default: frozenset[str]
    personal: frozenset[str] | None
    department: frozenset[str]
    department_available: bool
    legacy_grants: frozenset[str] | None
    employee_group_id: UUID | None = None
    department_group_id: UUID | None = None


@dataclass(frozen=True, repr=False)
class ModelAccessGuard:
    department_policy: str
    employee_override: str
    department_override: str
