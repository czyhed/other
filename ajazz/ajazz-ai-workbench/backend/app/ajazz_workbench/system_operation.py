"""Durably report the terminal state of one deployment-owned Compose job."""

import asyncio
import sys
from datetime import datetime
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench.audit import AuditSettings, Identifier, OperationAuditEvent, stage
from ajazz_workbench.config import get_settings


class JobCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enterprise: Identifier
    service: Literal["deploy-api", "restart-api", "backup-postgres", "cleanup-postgres"]
    container: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    finished: Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z$")]
    status: Literal["exited"]
    exit_code: Annotated[int, Field(ge=0, le=255)]

    def audit_event(self, enterprise: str):
        if self.enterprise != enterprise:
            raise ValueError("job belongs to a different enterprise")
        action, target = self.service.split("-", 1)
        resource_id = uuid5(NAMESPACE_URL, f"ajazz/{enterprise}/operations/{target}")
        # Docker retains nanoseconds. Preserve them in the identity even though SQL uses µs.
        operation_id = uuid5(resource_id, f"{action}/{self.container}/{self.finished}")
        return OperationAuditEvent(
            version=1,
            enterprise_id=enterprise,
            action=action,
            result="success" if self.exit_code == 0 else "failure",
            created_at=datetime.fromisoformat(self.finished),
            resource_id=resource_id,
            operation_id=operation_id,
            event_id=operation_id,
        )


async def report():
    if not AuditSettings().audit_enabled:
        raise ValueError("audit disabled")
    data = sys.stdin.buffer.read(2049)
    if len(data) > 2048:
        raise ValueError("oversized completion")
    cfg = get_settings()
    record = JobCompletion.model_validate_json(data).audit_event(cfg.dingtalk_corp_id)
    async with Redis.from_url(cfg.redis_url) as redis:
        await stage(redis, record)


if __name__ == "__main__":
    try:
        asyncio.run(report())
    except (ValueError, OSError, RedisError):
        sys.exit("Operation audit unavailable or invalid completion. Retain the job for replay.")
