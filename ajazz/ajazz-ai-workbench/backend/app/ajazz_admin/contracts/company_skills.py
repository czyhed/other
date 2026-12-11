from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PublishSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
    department_ids: list[UUID] = Field(min_length=1, max_length=200)
    # Transport envelope only; decoded bytes MUST be a native ZIP with SKILL.md.
    package_base64: str = Field(min_length=1, max_length=5_592_408)
