"""Application-owned v1 audit wire contract. There is deliberately no free-form detail field."""

import asyncio
import hashlib
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Annotated, ClassVar, Literal
from uuid import UUID, uuid4

from fastapi import Request
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    TypeAdapter,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings
from redis.asyncio import Redis
from redis.exceptions import RedisError


class AuditSettings(BaseSettings):
    audit_enabled: bool = False


# Values are controlled by the application; producers cannot supply column names or detail keys.
ACTIONS = {
    "login": ("auth", "session"),
    "login_failed": ("auth", "session"),
    "logout": ("auth", "session"),
    **dict.fromkeys(
        (
            "create_admin_account",
            "set_admin_account_status",
            "reset_admin_account_credential",
            "set_admin_account_dingtalk",
            "enable_admin_account",
            "disable_admin_account",
            "bind_admin_account_dingtalk",
            "unbind_admin_account_dingtalk",
        ),
        ("auth", "admin_account"),
    ),
    **dict.fromkeys(("admin_create_employee", "admin_update_employee"), ("auth", "employee")),
    **dict.fromkeys(
        (
            "admin_create_model_group",
            "admin_save_first_login_default",
            "admin_save_department_model_access",
            "admin_save_employee_model_access",
        ),
        ("auth", "model_access"),
    ),
    **dict.fromkeys(
        (
            "admin_gateway_save_policy",
            "admin_gateway_save_glossary",
            "admin_gateway_test",
            "admin_save_masking_settings",
        ),
        ("system", "gateway"),
    ),
    **dict.fromkeys(
        (
            "upload_skill",
            "scan_skill",
            "publish_skill",
            "withdraw_skill",
            "download_skill",
            "review_skill_content",
            "review_skill_security",
            "reject_skill",
        ),
        ("skill", "company_skill"),
    ),
    "publish_gateway_policy": ("system", "gateway"),
    "application_start": ("system", "application"),
    "audit_list": ("system", "audit_log"),
    "audit_detail": ("system", "audit_log"),
}
Identifier = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[\w.@:-]+$")]


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    actions: ClassVar = ACTIONS
    version: Literal[1]
    event_id: UUID
    enterprise_id: Identifier
    operation_id: UUID | None = None
    action: str
    actor_id: Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")]
    actor_role: Literal["superadmin", "admin", "employee", "unknown", "system"]
    actor_source: Literal["internal", "dingtalk", "unknown", "system"]
    resource_id: UUID | int | None
    result: Literal["success", "failure", "attempt"]
    ip: IPvAnyAddress | None
    request_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")] | None
    created_at: AwareDatetime

    @field_validator("version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("invalid version")
        return value

    @model_validator(mode="after")
    def validate_identity(self):
        if self.action not in self.actions:
            raise ValueError("unknown action")
        if self.actor_source in {"unknown", "system"}:
            if self.actor_id != self.actor_source or self.actor_role != self.actor_source:
                raise ValueError("invalid attribution")
        elif self.actor_source == "internal":
            UUID(self.actor_id)
            if self.actor_role not in {"admin", "superadmin"}:
                raise ValueError("invalid internal role")
        elif self.actor_role not in {"employee", "admin"}:
            raise ValueError("invalid directory role")
        return self

    def columns(self):
        category, resource_type = self.actions[self.action]
        detail = {"enterprise_id": self.enterprise_id, "actor_source": self.actor_source}
        if self.operation_id:
            detail["operation_id"] = str(self.operation_id)
        return {
            "category": category,
            "resource_type": resource_type,
            "action": self.action,
            "actor_id": self.actor_id,
            "actor_role": self.actor_role,
            "result": self.result,
            "resource_id": str(self.resource_id) if self.resource_id is not None else None,
            "detail_json": detail,
            "ip": str(self.ip) if self.ip else None,
            "request_id": self.request_id,
            "created_at": self.created_at,
        }


class ModelAuditEvent(AuditEvent):
    actions: ClassVar = {"model_call": ("model", "model")}
    action: Literal["model_call"]
    actor_source: Literal["dingtalk"]
    actor_role: Literal["employee"]
    resource_id: Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\x00]+$")]
    result: Literal["completed", "failed", "stopped", "interrupted", "incomplete", "pending-verification", "rejected"]
    request_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")]
    operation_id: None = None

    def columns(self):
        columns = super().columns()
        columns["detail_json"]["request_id"] = self.request_id
        return columns


class OperationAuditEvent(AuditEvent):
    actions: ClassVar = {
        "deploy": ("system", "application"),
        "restart": ("system", "application"),
        "backup": ("system", "database_backup"),
        "cleanup": ("system", "database_backup"),
    }
    actor_id: Literal["system"] = "system"
    actor_role: Literal["system"] = "system"
    actor_source: Literal["system"] = "system"
    result: Literal["success", "failure"]
    resource_id: UUID
    operation_id: UUID
    ip: None = None
    request_id: None = None


AuditDelivery = TypeAdapter(ModelAuditEvent | OperationAuditEvent | AuditEvent)


def stream(enterprise: str) -> str:
    digest = hashlib.sha256(enterprise.encode()).hexdigest()
    return f"platform-audit:{{{digest}}}:events"


def event(
    request: Request | None,
    enterprise: str,
    action: str,
    *,
    actor="unknown",
    role="unknown",
    source="unknown",
    result="success",
    resource=None,
    operation_id=None,
    created_at: datetime | None = None,
) -> AuditEvent:
    try:
        peer = ip_address(request.client.host) if request and request.client else None
    except ValueError:
        peer = None
    contract = ModelAuditEvent if action == "model_call" else AuditEvent
    return contract(
        version=1,
        event_id=uuid4(),
        created_at=created_at or datetime.now(UTC),
        enterprise_id=enterprise,
        action=action,
        actor_id=actor,
        actor_role=role,
        actor_source=source,
        result=result,
        resource_id=resource,
        operation_id=operation_id,
        ip=peer,
        request_id=getattr(request.state, "request_id", None) if request else None,
    )


async def enqueue(redis: Redis, record: AuditEvent):
    await redis.xadd(stream(record.enterprise_id), {"event": record.model_dump_json()})


@asynccontextmanager
async def durable_pipeline(redis: Redis):
    # WAITAOF must follow the writes on the same connection, even on a retry.
    async with redis.pipeline(transaction=False) as pipe:
        yield pipe
        pipe.execute_command("WAITAOF", 1, 0, 2000)
        *_, (local, _) = await pipe.execute()
        if local != 1:
            raise RedisError("audit persistence unavailable")


async def stage_payloads(redis: Redis, enterprise: str, payloads: list[str]):
    async with durable_pipeline(redis) as pipe:
        for payload in payloads:
            pipe.xadd(stream(enterprise), {"event": payload})


async def stage(redis: Redis, record: AuditEvent):
    await stage_payloads(redis, record.enterprise_id, [record.model_dump_json()])


async def observe(redis, request, enterprise, action, **fields):
    try:
        if not AuditSettings().audit_enabled:
            return
        async with asyncio.timeout(1):
            await enqueue(redis, event(request, enterprise, action, **fields))
    except (ValueError, RedisError, TimeoutError):
        logging.getLogger("uvicorn.error").warning("platform_audit_gap action=%s", action)
