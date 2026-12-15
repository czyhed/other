from typing import Literal
from uuid import UUID

from ajazz_workbench.models import EmploymentStatus
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CreateDepartment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)

    @field_validator("name")
    @classmethod
    def department_name(cls, name: str) -> str:
        if name == "待分配" or not name.isprintable():
            raise ValueError("Invalid department name")
        return name


class DepartmentView(BaseModel):
    id: UUID
    name: str
    source: Literal["local", "dingtalk", "unassigned", "unknown"]


class Departments(BaseModel):
    items: list[DepartmentView]


class EmployeeView(BaseModel):
    id: UUID
    name: str
    department_id: UUID
    department: str
    status: EmploymentStatus
    verification_status: Literal["pending", "verified"]


class Employees(BaseModel):
    items: list[EmployeeView]
    total: int


class CreateEmployee(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stable_user_id: str = Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")
    name: str = Field(min_length=1, max_length=128)
    department_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def display_name(cls, value: str) -> str:
        name = value.strip()
        if not name or not name.isprintable():
            raise ValueError("Invalid display name")
        return name


class UpdateEmployee(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department_id: UUID | None = None
    status: EmploymentStatus | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Supply a department id or status")
        return self
