from typing import Annotated
from uuid import UUID

from ajazz_workbench.contracts.company_skills import SubmitSkill
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints


class AdminSubmitSkill(SubmitSkill):
    # Legacy upload clients can still submit. Only publish selects an audience.
    department_ids: list[UUID] | None = Field(default=None, max_length=200)


class PublishSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department_ids: list[UUID] = Field(min_length=1, max_length=200)


class ReviewSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passed: StrictBool


class RejectSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]
