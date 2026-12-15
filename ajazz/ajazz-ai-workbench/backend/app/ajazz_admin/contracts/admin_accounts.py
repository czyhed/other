from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

Username = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,127}$")]
Credential = Annotated[SecretStr, Field(min_length=16, max_length=256)]
StableUserID = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,256}$")]


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username
    password: Credential


class AccountChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_generation: int = Field(ge=1, le=2**53 - 1)


class AccountStatusChange(AccountChange):
    enabled: bool


class AccountCredentialReset(AccountChange):
    password: Credential


class AccountDingTalkChange(AccountChange):
    # An operator-supplied, independently verified enterprise unionId; null withdraws approval.
    stable_user_id: StableUserID | None


class AccountView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    username: str
    role: Literal["admin"] = "admin"
    enabled: bool
    dingtalk_bound: bool
    generation: int


class AccountPage(BaseModel):
    items: list[AccountView]
    total: int
