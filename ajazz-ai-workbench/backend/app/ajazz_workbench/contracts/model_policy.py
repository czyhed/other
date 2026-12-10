from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ajazz_workbench.contracts.gateway_v1 import CapabilityDeclaration


class AuthorizedModel(BaseModel):
    id: str
    display_name: str
    capabilities: CapabilityDeclaration


class EmployeeModelPolicy(BaseModel):
    version: str | None = None
    gateway_status: Literal["unconfigured", "unavailable", "no-access", "test-only", "ready"]
    models: tuple[AuthorizedModel, ...] = ()


class ModelTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=256)


class ModelTestResult(BaseModel):
    model_id: str
    policy_version: str
    status: Literal["test-completed"] = "test-completed"
