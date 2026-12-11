from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from ajazz_workbench.contracts.model_policy import AuthorizedModel
from pydantic import BaseModel, ConfigDict, Field, StringConstraints


@dataclass(frozen=True)
class ModelAccessTarget:
    kind: Literal["employee", "department"]
    id: UUID


ModelId = Annotated[str, StringConstraints(min_length=1, max_length=256)]
ModelIds = Annotated[list[ModelId], Field(max_length=256)]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
GroupModelIds = Annotated[ModelIds, Field(min_length=1)]
InactiveReason = Literal[
    "employee_disabled",
    "employee_unverified",
    "department_rule_unavailable",
    "not_in_department",
    "not_in_catalog",
    "legacy_grant_missing",
]


class InactiveModel(BaseModel):
    model_id: str
    reason: InactiveReason


class _AccessView(BaseModel):
    department_id: UUID
    revision: int
    model_group_id: UUID | None
    effective_model_ids: list[str]
    inactive_models: list[InactiveModel]


class DepartmentModelAccess(_AccessView):
    configured_model_ids: list[str]


class EmployeeModelAccess(_AccessView):
    employee_id: UUID
    mode: Literal["default", "custom", "group"]
    configured_model_ids: list[str] | None
    enterprise_default_model_ids: list[str]
    department_model_ids: list[str]


class RevisionedModelAccessWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=0)


class CustomizeDepartmentModelAccess(RevisionedModelAccessWrite):
    model_ids: ModelIds


class GroupDepartmentModelAccess(RevisionedModelAccessWrite):
    model_group_id: UUID


DepartmentModelAccessWrite = CustomizeDepartmentModelAccess | GroupDepartmentModelAccess


class _EmployeeModelAccessWrite(RevisionedModelAccessWrite):
    expected_department_id: UUID


class InheritEmployeeModelAccess(_EmployeeModelAccessWrite):
    mode: Literal["default"]


class CustomizeEmployeeModelAccess(_EmployeeModelAccessWrite):
    mode: Literal["custom"]
    model_ids: ModelIds


class GroupEmployeeModelAccess(_EmployeeModelAccessWrite):
    mode: Literal["group"]
    model_group_id: UUID


EmployeeModelAccessWrite = Annotated[
    InheritEmployeeModelAccess | CustomizeEmployeeModelAccess | GroupEmployeeModelAccess,
    Field(discriminator="mode"),
]


class ModelGroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: GroupName
    model_ids: GroupModelIds


class ModelGroup(ModelGroupCreate):
    id: UUID


class ModelGroups(BaseModel):
    items: list[ModelGroup]


class _ErrorCode(BaseModel):
    code: str


class _ErrorResponse(BaseModel):
    error: _ErrorCode


class AdminCatalog(BaseModel):
    items: tuple[AuthorizedModel, ...]
    writes_enabled: bool
