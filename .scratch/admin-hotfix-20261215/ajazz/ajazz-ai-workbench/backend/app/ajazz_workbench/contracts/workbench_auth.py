"""Public desktop protocol. The OAuth provider's credentials never cross this boundary."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ajazz_workbench.contracts.model_policy import EmployeeModelPolicy


class DesktopStart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    code_challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class DesktopResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    code_verifier: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class ExchangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    state: str = Field(pattern=r"^[!-~]{1,256}$")
    redirect_uri: str = Field(max_length=64)
    code_verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$")


class HeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    inference_token: str | None = Field(repr=False)


class HeartbeatResponse(BaseModel):
    expires_in: int


class WorkbenchToken(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int


class EmployeeProfile(BaseModel):
    id: str
    name: str
    department: str
    workspace_id: UUID = Field(
        description="The employee UUID is the stable default workspace UUID."
    )
    model_policy: EmployeeModelPolicy
