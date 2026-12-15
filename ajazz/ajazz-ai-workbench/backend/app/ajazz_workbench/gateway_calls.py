"""Employee gateway.v1 admission shared by isolated tests and explicit server deployment."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic_ns
from typing import Literal, Self
from uuid import NAMESPACE_OID, UUID, uuid4, uuid5

import anyio
from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.types import Send

from ajazz_workbench.audit import observe
from ajazz_workbench.config import GatewayConfig, Settings
from ajazz_workbench.contracts.gateway_governance import GovernancePolicy, TextField
from ajazz_workbench.contracts.gateway_v1 import (
    GatewayRequestV1,
    GatewayResponseV1,
    ProcessedPayload,
    TaskState,
    TokenUsage,
)
from ajazz_workbench.contracts.usage import (
    ScheduledUsagePrice,
    UsageCallStatus,
    UsageErrorCategory,
    UsageEvent,
    UsagePrice,
)
from ajazz_workbench.effective_gateway_policy import EffectivePolicy
from ajazz_workbench.gateway_deployment import DeploymentUnavailable, gateway_config, namespace
from ajazz_workbench.gateway_governance import apply_text
from ajazz_workbench.magpie_stream import stream_text
from ajazz_workbench.model_policy import ModelTestError, dispatch_test_text, employee_model_policy
from ajazz_workbench.repositories.gateway_governance import policy_key, read_policy
from ajazz_workbench.repositories.model_access import access_key
from ajazz_workbench.repositories.roster import RosterEntry
from ajazz_workbench.services.usage_events import UsageRecorder

_LOG = logging.getLogger(__name__)


class TextCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Literal[True] = True
    image: Literal[False] = False
    streaming: bool = True  # Model declaration, not a request for SSE.


class BoundedPayload(ProcessedPayload):
    prompt: str = Field(min_length=1, max_length=32768)
    processed_context: str | None = Field(default=None, max_length=32768)


class GatewayCall(GatewayRequestV1):
    capability: TextCapability
    payload: BoundedPayload
    model_id: str = Field(min_length=1, max_length=256)
    reasoning_effort: Literal["low", "medium", "high", "max"] | None = None
    source: Literal["text"]
    department_id: UUID | None = None  # Compatibility hint, never used for authorization.


class AdmissionError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code


class InferenceStreamResponse(StreamingResponse):
    def __init__(
        self,
        chunks: AsyncGenerator[bytes, None],
        *,
        media_type: str,
        headers: Mapping[str, str],
        on_close: Callable[[], Awaitable[None]] | None = None,
    ):
        super().__init__(chunks, media_type=media_type, headers=headers)
        self._chunks = chunks
        self._on_close = on_close

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # A disconnect during send can leave the body suspended at a yield.
            with anyio.CancelScope(shield=True):
                try:
                    await self._chunks.aclose()
                finally:
                    if self._on_close is not None:
                        await self._on_close()


# Compare the authorization and redaction inputs used to prepare this call before
# spending quota. Edits to other employees or departments leave these inputs intact.
_RESERVE = """
local revision = redis.call('HGET', KEYS[6], 'revision')
if not revision and redis.call('EXISTS', KEYS[6]) == 0 then revision = '0' end
if revision ~= ARGV[11] then return 'policy_changed' end
if ARGV[8] ~= '' then
    if redis.call('GET',KEYS[4]) ~= ARGV[8] then return 'policy_changed' end
    if (redis.call('HGET',KEYS[5],'employee:'..ARGV[3]) or '') ~= ARGV[9] or
       (redis.call('HGET',KEYS[5],'department:'..ARGV[2]) or '') ~= ARGV[10] then
        return 'policy_changed'
    end
end
if redis.call('HGET',KEYS[1],'policy') ~= ARGV[1] then return 'policy_changed' end
if ARGV[9] == '' and redis.call('HGET',KEYS[3],ARGV[7]) ~= ARGV[5] then
    return 'model_not_authorized'
end
if redis.call('EXISTS',KEYS[2]) ~= 0 then return 'duplicate_call' end
local budget=redis.call('HGET',KEYS[1],'available_calls')
if budget~='unlimited' and (not budget or not string.match(budget,'^[1-9][0-9]*$')) then return 'quota_denied' end
local rpm = tonumber(ARGV[12])
if rpm > 0 then
    if tonumber(redis.call('GET', KEYS[7]) or '0') >= rpm then return 'rate_limited' end
    if redis.call('INCR', KEYS[7]) == 1 then redis.call('EXPIRE', KEYS[7], 60) end
end
redis.call('HINCRBY',KEYS[1],'used_calls',1)
if budget~='unlimited' then redis.call('HINCRBY',KEYS[1],'available_calls',-1) end
redis.call('HSET',KEYS[2],'department_id',ARGV[2],'employee_id',ARGV[3],'task_id',ARGV[4],
           'policy_version',ARGV[5],'redaction_version',ARGV[6],'model_id',ARGV[7],
           'governance_revision',revision,
           'state','pending','usage_status','unknown','fee_status','unknown')
return 'reserved'
"""


@dataclass(repr=False)
class CallUsage:
    recorder: UsageRecorder
    ledger: Redis
    request: Request
    event: UsageEvent | None
    started_ns: int
    price_schedule: tuple[ScheduledUsagePrice, ...]
    _dispatch: asyncio.Task[None] | None = field(init=False, default=None)
    _settled: bool = field(init=False, default=False)
    _receipt: TokenUsage | None = field(init=False, default=None)
    _receipt_conflict: bool = field(init=False, default=False)

    @classmethod
    def for_employee(
        cls, settings: Settings, employee: RosterEntry, redis: Redis, call_id: UUID, request: Request,
    ) -> Self:
        # The client may reuse its trace header for distinct inference requests.
        request_id = uuid4()
        request.state.request_id = str(request_id)
        try:
            event = UsageEvent(
                schema_version=2,
                request_id=request_id,
                enterprise_id=settings.dingtalk_corp_id,
                call_id=call_id,
                employee_id=employee.employee_id,
                department_id=employee.department_id,
                started_at=datetime.now(UTC),
                model_id="unknown",
                dispatched=True,
                status="started",
            )
        except ValidationError:
            _LOG.warning("usage_event_write_failed reason=invalid_identity_metadata")
            event = None
        recorder = UsageRecorder(redis, versioned=settings.usage_versioned_events_enabled)
        return cls(recorder, redis, request, event, monotonic_ns(), settings.usage_price_schedule)

    def identify_model(self, model_id: str) -> None:
        if self.event is not None:
            self.event = self.event.model_copy(update={"model_id": model_id})

    async def reject(self, code: str, *, client_call_id: bool = False) -> None:
        if self.event is None or self._dispatch is not None or code == "duplicate_call":
            return
        error: UsageErrorCategory = {
            "quota_denied": "quota_rejected",
            "redaction_not_confirmed": "redaction_rejected",
        }.get(code, "admission_rejected")
        fields = self.event.model_dump()
        if client_call_id:
            # Repeated denials share one employee usage row. A later admission keeps the client ID.
            call_id = uuid5(NAMESPACE_OID, f"ajazz gateway rejection:{self.event.employee_id}:{self.event.call_id}")
            request_id = uuid5(self.event.denial_outcome_id(call_id, error), code)
            fields.update(call_id=call_id, request_id=request_id)
            self.request.state.request_id = str(request_id)
        fields.update(
            dispatched=False,
            status="rejected",
            duration_ms=(monotonic_ns() - self.started_ns) // 1_000_000,
            error_category=error,
        )
        await self.record_outcome(UsageEvent(**fields))

    async def record_outcome(self, event: UsageEvent) -> None:
        await self.recorder.emit(event)
        await observe(
            self.ledger, self.request, event.enterprise_id, "model_call",
            actor=getattr(self.request.state, "verified_dingtalk_id", None), role="employee", source="dingtalk",
            resource=event.model_id, result=event.status, created_at=event.started_at,
        )

    def mark_dispatched(self) -> None:
        # Start the write at the transport attempt without delaying the model request.
        if self.event is not None and self._dispatch is None:
            event = self.event
            rate = max(
                (
                    rate
                    for rate in self.price_schedule
                    if rate.model_id == event.model_id and rate.effective_at <= event.started_at
                ),
                key=lambda rate: rate.effective_at,
                default=None,
            )
            if rate is not None:
                price = UsagePrice(
                    version=rate.version,
                    input_usd_per_million=rate.input_usd_per_million,
                    output_usd_per_million=rate.output_usd_per_million,
                )
                self.event = event.model_copy(update={"price": price})
            self._dispatch = asyncio.create_task(self.recorder.emit(self.event))

    def confirm(self, usage: TokenUsage | None) -> None:
        if usage is None or usage.total_tokens > 2**63 - 1:
            return
        if self._receipt is None:
            self._receipt = usage
        elif self._receipt != usage:
            self._receipt_conflict = True

    async def fail(self, error: UsageErrorCategory) -> None:
        status: UsageCallStatus = {
            "interrupted": "interrupted",
            "timeout": "pending-verification",
            "invalid_response": "pending-verification",
        }.get(error, "failed")
        await self.finish(status, error_category=error)

    async def finish(
        self,
        status: UsageCallStatus,
        *,
        error_category: UsageErrorCategory | None = None,
    ) -> None:
        if self.event is None or self._dispatch is None or self._settled:
            return
        self._settled = True
        fields = self.event.model_dump(exclude={"event_id"})
        fields.update(
            status=status,
            duration_ms=(monotonic_ns() - self.started_ns) // 1_000_000,
            error_category=error_category,
        )
        usage = self._receipt
        if self._receipt_conflict:
            fields["usage_status"] = "pending"
        elif usage is not None:
            fields.update(
                usage_status="confirmed",
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
            )
        with anyio.CancelScope(shield=True):
            await self._dispatch
            await self.record_outcome(UsageEvent(**fields))


@dataclass(repr=False)
class ReservedCall:
    config: GatewayConfig
    ledger: Redis
    entry: str
    task_id: UUID
    call_id: UUID
    model_id: str
    content: str  # Already redacted; never serialize or persist this field.
    usage: CallUsage
    governance: GovernancePolicy

    reasoning_effort: str | None = None
    messages: list[dict] | None = None
    tools: list[dict] | None = None
    has_images: bool = False

    def response(self, state: TaskState, text: str | None = None) -> GatewayResponseV1:
        return GatewayResponseV1(
            task_id=self.task_id,
            call_id=self.call_id,
            state=state,
            output_chunk=text,
            redaction_status="passed",
            quota_status="reserved",
            image_status="authorized-unredacted" if self.has_images else "not-present",
        )

    async def finish(
        self,
        state: TaskState,
        text: str | None,
        usage: TokenUsage | None,
        response_digest: str | None = None,
        *,
        error_category: UsageErrorCategory | None = None,
    ) -> GatewayResponseV1:
        if error_category is None:
            self.usage.confirm(usage)
            await self.usage.finish("completed" if state == TaskState.COMPLETED else "incomplete")
        else:
            await self.usage.fail(error_category)
        response = self.response(state, text)
        metadata = {"state": state.value}
        if usage is not None:
            metadata.update({key: str(count) for key, count in usage.model_dump().items()})
            metadata["usage_status"] = "reconciled"
        if response_digest:
            metadata["magpie_response_sha256"] = response_digest
        await self.ledger.hset(self.entry, mapping=metadata)
        if usage is not None:
            response.usage_status = "reconciled"
        return response

    @asynccontextmanager
    async def stream_parts(self):
        try:
            async with aclosing(
                stream_text(
                    self.config,
                    self.model_id,
                    self.content,
                    self.reasoning_effort,
                    messages=self.messages,
                    tools=self.tools,
                    on_dispatch=self.usage.mark_dispatched,
                    on_usage=self.usage.confirm,
                    protection=self.governance.protection,
                )
            ) as parts:
                yield parts
        finally:
            await self.usage.fail("interrupted")

    async def complete(self):
        if self.messages is not None or self.tools:
            text = []
            async with self.stream_parts() as parts:
                async for part in parts:
                    if part.text:
                        text.append(part.text)
                    if part.state != TaskState.STREAMING:
                        response = await self.finish(
                            part.state,
                            "".join(text) or None,
                            part.usage,
                            part.response_digest,
                            error_category=part.error_category,
                        )
                        response.tool_calls, response.finish_reason = (
                            part.tool_calls,
                            part.finish_reason,
                        )
                        return response
            raise AdmissionError(502, "result_pending_verification")
        try:
            completion = await dispatch_test_text(
                self.config,
                self.model_id,
                self.content,
                max_tokens=None if self.config.deployment_digest else 256,
                reasoning_effort=self.reasoning_effort,
                on_dispatch=self.usage.mark_dispatched,
                allow_unverified_usage=True,
                protection=self.governance.protection,
            )
        except ModelTestError as exc:
            await self.usage.fail(exc.error_category)
            raise AdmissionError(502, "result_pending_verification") from None
        except asyncio.CancelledError:
            await self.usage.fail("interrupted")
            raise
        choice = completion.choices[0]
        state = (
            TaskState.COMPLETED
            if choice.finish_reason == "stop" and choice.message.content
            else TaskState.INCOMPLETE
        )
        return await self.finish(state, choice.message.content, completion.usage)

    async def events(self):
        async with self.stream_parts() as parts:
            async for part in parts:
                response = self.response(part.state, part.text)
                if part.state != TaskState.STREAMING:
                    try:
                        response = await self.finish(
                            part.state,
                            part.text,
                            part.usage,
                            part.response_digest,
                            error_category=part.error_category,
                        )
                    except RedisError:
                        response = self.response(TaskState.FEE_OR_RESULT_PENDING_VERIFICATION)
                response.tool_calls = part.tool_calls
                response.finish_reason = part.finish_reason
                data = response.model_dump_json()
                yield f"event: gateway\ndata: {data}\n\n".encode()


@dataclass(frozen=True, repr=False)
class PayloadGuard:
    governance: GovernancePolicy
    department: re.Pattern[str]

    def text(self, field: TextField, value: str, *, preserve: bool = False) -> str:
        # Evaluate the original decoded input, before either mask can hide a blocked term.
        result = apply_text(self.governance, field, value)
        if result.disposition == "blocked" or result.preview is None:
            raise AdmissionError(403, "redaction_not_confirmed")
        if preserve:
            if result.disposition != "passed" or self.department.search(value):
                raise AdmissionError(403, "redaction_not_confirmed")
            return value
        masked = self.department.sub("[REDACTED]", result.preview)
        if self.department.search(masked):
            raise AdmissionError(403, "redaction_not_confirmed")
        return masked

    def tree(self, field: TextField, value, *, preserve: bool = False):
        if isinstance(value, str):
            return self.text(field, value, preserve=preserve)
        if field == "tool" and type(value) in (int, float):
            # A numeric identifier cannot safely be rewritten as a string placeholder.
            self.text(field, str(value), preserve=True)
            return value
        if isinstance(value, list):
            return [self.tree(field, item, preserve=preserve) for item in value]
        if isinstance(value, dict):
            return {
                self.text(field, key, preserve=True): self.tree(field, item, preserve=preserve)
                for key, item in value.items()
            }
        return value

    def check_keys(self, item: dict) -> None:
        if not isinstance(item, dict):
            raise AdmissionError(400, "invalid_request")
        if any(self.department.search(key) for key in item):
            raise AdmissionError(403, "redaction_not_confirmed")

    def message(self, item: dict) -> dict:
        self.check_keys(item)
        role = item["role"]
        field: TextField = "message"
        if role in ("system", "developer"):
            field = "system"
        elif role == "tool":
            field = "tool"
        for key, value in item.items():
            if key == "tool_calls":
                for call in value:
                    self.tool(call, invocation=True)
            elif key == "content" and isinstance(value, list):
                # Only a typed, validated image part is exempt; tool input keys never are.
                for part in value:
                    self.check_keys(part)
                    if part["type"] == "text":
                        part["text"] = self.text(field, part["text"])
            elif key in ("content", "reasoning_content"):
                item[key] = self.tree(field, value)
            else:
                self.tree("tool" if key == "tool_call_id" else field, value, preserve=True)
        return item

    def tool(self, item: dict, *, invocation: bool) -> dict:
        # Tool names, correlation IDs and schema identifiers must not be rewritten.
        self.check_keys(item)
        fn = item["function"]
        self.check_keys(fn)
        free = "arguments" if invocation else "description"
        self.tree("tool", {k: v for k, v in item.items() if k != "function"}, preserve=True)
        self.tree("tool", {k: v for k, v in fn.items() if k != free}, preserve=True)
        if not invocation:
            if free in fn:
                fn[free] = self.tree("tool", fn[free])
            return item
        decoded = json.loads(fn["arguments"])
        if not isinstance(decoded, dict):
            raise TypeError
        fn["arguments"] = json.dumps(
            self.tree("tool", decoded), ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        )
        return item


async def admit_call(
    settings: Settings,
    employee: RosterEntry,
    ledger: Redis,
    call: GatewayCall,
    *,
    usage: CallUsage,
    prepare_content: Callable[[PayloadGuard], str] | None = None,
) -> ReservedCall:
    try:
        config = gateway_config(settings)
    except DeploymentUnavailable:
        raise AdmissionError(503, "gateway_unconfigured") from None
    if config is None:
        raise AdmissionError(503, "gateway_unconfigured")
    catalog = await employee_model_policy(settings, employee, ledger, config=config)
    if catalog.gateway_status == "unavailable" or (prepare_content is not None and catalog.gateway_status != "ready"):
        raise AdmissionError(503, "gateway_unavailable")
    has_images = any(
        isinstance(message.content, list)
        and any(part.type == "image_url" for part in message.content)
        for message in (call.payload.messages or [])
    )
    if has_images != call.capability.image:
        raise AdmissionError(422, "image_capability_mismatch")
    if catalog.version != call.model_policy_version or not any(
        item.id == call.model_id
        and item.capabilities.text
        and (not has_images or item.capabilities.image)
        for item in catalog.models
    ):
        raise AdmissionError(403, "model_not_authorized")
    usage.identify_model(call.model_id)
    prefix = namespace(settings)
    budget = f"{prefix}:department:{employee.department_id}"
    access = catalog._access
    if config.deployment_digest is not None and access is None:
        raise AdmissionError(503, "gateway_unavailable")
    snapshot = access.department_policy if access else await ledger.hget(budget, "policy")
    try:
        policy = EffectivePolicy.model_validate_json(snapshot or "{}")
    except ValidationError:
        raise AdmissionError(403, "redaction_not_confirmed") from None
    if access is None and call.model_id not in policy.model_ids:
        raise AdmissionError(403, "model_not_authorized")
    if (
        call.redaction_policy_version is not None
        and policy.redaction_version != call.redaction_policy_version
    ):
        raise AdmissionError(403, "redaction_not_confirmed")
    try:
        governance = await read_policy(ledger, settings.dingtalk_corp_id)
    except RedisError:
        raise AdmissionError(503, "gateway_unavailable") from None
    pattern = re.compile(
        "|".join(re.escape(term) for term in sorted(policy.mask_literals, key=len, reverse=True))
    )
    guard = PayloadGuard(governance, pattern)
    if prepare_content is not None:
        # The native adapter owns the real decoded body, not the GatewayCall placeholder.
        content = prepare_content(guard)
        messages, tools = None, None
    else:
        payload = call.payload
        content = guard.text(
            "message", "\n\n".join(s for s in (payload.processed_context, payload.prompt) if s)
        )
        try:
            messages = [
                guard.message(msg.model_dump(exclude_none=True)) for msg in payload.messages or []
            ] or None
            tools = [guard.tool(tool.model_dump(), invocation=False) for tool in payload.tools]
        except (ValueError, TypeError, RecursionError):
            raise AdmissionError(403, "redaction_not_confirmed") from None
    entry = f"{prefix}:call:{call.call_id}"
    decision = await ledger.eval(
        _RESERVE,
        7,
        budget,
        entry,
        f"{prefix}:employee:{employee.employee_id}",
        f"{prefix}:deployment",
        access_key(prefix),
        policy_key(settings.dingtalk_corp_id),
        f"{prefix}:rpm:{employee.employee_id}",
        snapshot,
        str(employee.department_id),
        str(employee.employee_id),
        str(call.task_id),
        catalog.version,
        policy.redaction_version,
        call.model_id,
        config.deployment_digest or "",
        access.employee_override if access else "",
        access.department_override if access else "",
        governance.revision,
        governance.protection.requests_per_minute or 0,
    )
    if decision != "reserved":
        statuses = {"quota_denied": 429, "rate_limited": 429, "model_not_authorized": 403}
        raise AdmissionError(statuses.get(decision, 409), decision)
    return ReservedCall(
        config,
        ledger,
        entry,
        call.task_id,
        call.call_id,
        call.model_id,
        content,
        usage,
        governance,
        call.reasoning_effort,
        messages,
        tools,
        has_images,
    )
