import re
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

MODEL_ID_MAX_LENGTH = 256
ModelId = Annotated[str, StringConstraints(min_length=1, max_length=MODEL_ID_MAX_LENGTH)]
ModelIds = Annotated[list[ModelId], Field(max_length=256)]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
GroupModelIds = Annotated[ModelIds, Field(min_length=1)]
EmployeeModelAccessMode = Literal["default", "custom", "group"]

REQUIRED_MODEL_NAMES = (
    "claude-sonnet-5", "claude-sonnet-5-5", "deepseek-v4.1-flash", "glm-5.3-flash",
    "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6-astra",
    "gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "MiniMax-M4", "gemini-nano-banana-3",
)


def gateway_model_name(model_id: str) -> str | None:
    """Strip only the provider prefix, never an upstream model namespace."""
    if not 1 <= len(model_id) <= MODEL_ID_MAX_LENGTH:
        return None
    provider, separator, name = model_id.partition("/")
    if not separator:
        return provider
    return name if provider and name else None


def _validate_required_bindings(bindings: tuple[str, ...]) -> tuple[str, ...]:
    names = set()
    for binding in bindings:
        name = gateway_model_name(binding)
        if (name not in REQUIRED_MODEL_NAMES or name in names
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", binding)):
            raise ValueError("Each binding must name a distinct required model exactly")
        names.add(name)
    return bindings


RequiredModelBindings = Annotated[
    tuple[ModelId, ...], Field(max_length=len(REQUIRED_MODEL_NAMES)),
    AfterValidator(_validate_required_bindings),
]


class ModelGroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: GroupName
    model_ids: GroupModelIds


class ModelGroup(ModelGroupCreate):
    id: UUID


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
    # An automatic ceiling usable for personal access but not for first-login groups.
    personal_only_department: frozenset[str] | None = None

    @property
    def inherits_implicitly(self) -> bool:
        # Any explicit override, including JSON null (inherit), clears legacy_grants.
        # An explicit deployment baseline, including [], supplies personal instead.
        return self.personal is None and self.legacy_grants is not None


@dataclass(frozen=True, repr=False)
class ModelAccessGuard:
    department_policy: str
    employee_override: str
    department_override: str
