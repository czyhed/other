from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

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
