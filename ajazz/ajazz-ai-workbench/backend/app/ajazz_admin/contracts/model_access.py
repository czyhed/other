from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from ajazz_workbench.contracts.model_access import (
    EmployeeModelAccessMode,
    GroupModelIds,
    ModelGroup,
    ModelIds,
)
from ajazz_workbench.contracts.model_policy import AuthorizedModel
from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer


@dataclass(frozen=True)
class ModelAccessTarget:
    kind: Literal["employee", "department"]
    id: UUID


InactiveReason = Literal[
    "employee_disabled",
    "employee_unverified",
    "department_rule_unavailable",
    "not_in_department",
    "not_in_catalog",
    "text_not_supported",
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
    mode: EmployeeModelAccessMode
    configured_model_ids: list[str] | None
    enterprise_default_model_ids: list[str]
    department_model_ids: list[str]
    custom_department_model_ids: list[str]
    group_department_model_ids: list[str]
    requires_explicit_restore: bool
    is_first_login_group: bool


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


class ModelGroups(BaseModel):
    items: list[ModelGroup]


class FirstLoginDefault(BaseModel):
    revision: int
    model_group_id: UUID | None
    model_ids: GroupModelIds | None = None

    @model_serializer(mode="wrap")
    def serialize(self, serialize_fields: SerializerFunctionWrapHandler):
        data = serialize_fields(self)
        if self.model_ids is None:
            data.pop("model_ids", None)
        return data


class FirstLoginGroupWrite(RevisionedModelAccessWrite):
    model_group_id: UUID | None


class FirstLoginModelsWrite(RevisionedModelAccessWrite):
    model_ids: GroupModelIds


FirstLoginDefaultWrite = FirstLoginGroupWrite | FirstLoginModelsWrite


class _ErrorCode(BaseModel):
    code: str


class _ErrorResponse(BaseModel):
    error: _ErrorCode


class RequiredModel(BaseModel):
    name: str
    model_id: str | None
    status: Literal["available", "missing", "ambiguous"]


class AdminCatalog(BaseModel):
    items: tuple[AuthorizedModel, ...]
    writes_enabled: bool
    required_models: tuple[RequiredModel, ...] | None = None
