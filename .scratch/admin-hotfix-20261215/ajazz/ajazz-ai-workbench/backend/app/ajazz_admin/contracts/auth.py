from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=256)


class Csrf(BaseModel):
    csrf_token: str


class AdminSessionView(Csrf):
    role: Literal["admin", "superadmin"]


class DingTalkStart(BaseModel):
    authorization_url: str
    expires_in: int
