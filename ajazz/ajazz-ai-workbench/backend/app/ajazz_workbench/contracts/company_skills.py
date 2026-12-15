from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ajazz_workbench.models import CompanySkillRelease


class CompanySkillView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    enterprise_id: str
    skill_name: str
    description: str
    version: str
    department_ids: list[str]
    status: Literal["published", "withdrawn"]
    sha256: str
    signature: str
    signing_key_id: str
    public_key: str
    size_bytes: int
    published_at: datetime
    source: Literal["company"] = "company"
    download_url: str = ""


class CompanySkills(BaseModel):
    items: list[CompanySkillView]


def release_view(row: CompanySkillRelease) -> CompanySkillView:
    view = CompanySkillView.model_validate(row)
    view.download_url = f"/api/workbench/skills/{row.id}/download"
    return view


class SubmitSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
    package_base64: str = Field(min_length=1, max_length=5_592_408, repr=False)


class SubmissionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    skill_name: str
    description: str
    version: str
    status: Literal["pending", "published", "rejected", "withdrawn"]
    size_bytes: int
    sha256: str
    submitted_at: datetime
    content_passed: bool | None
    security_passed: bool | None
    rejection_reason: str | None
    release_id: UUID | None


class SkillSubmissions(BaseModel):
    items: list[SubmissionView]
