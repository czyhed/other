from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TaskState(StrEnum):
    LOCAL_PRECHECK = "local-precheck"
    EMPLOYEE_CONFIRMATION = "employee-confirmation"
    GATEWAY_AUTHORIZING = "gateway-authorizing"
    REDACTING = "redacting"
    STREAMING = "streaming"
    COMPLETED = "completed"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    INCOMPLETE = "incomplete"
    REJECTED = "rejected"
    FAILED = "failed"
    FEE_OR_RESULT_PENDING_VERIFICATION = "fee-or-result-pending-verification"


class CapabilityDeclaration(BaseModel):
    text: bool = True
    image: bool = False
    streaming: bool = True


class ToolFunction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    arguments: str = Field(max_length=32768)


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    type: Literal["function"] = "function"
    function: ToolFunction


class ToolDefinitionFunction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    description: str = Field(default="", max_length=8192)
    parameters: dict = Field(default_factory=dict)


class ToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["function"] = "function"
    function: ToolDefinitionFunction


class ImageReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(
        max_length=2_800_000, pattern=r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$"
    )
    detail: Literal["auto", "low", "high"] = "auto"


class ContentPart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "image_url"]
    text: str | None = Field(default=None, max_length=32768)
    image_url: ImageReference | None = None

    @model_validator(mode="after")
    def valid_part(self):
        if (self.type == "text" and (self.text is None or self.image_url is not None)) or (
            self.type == "image_url" and (self.image_url is None or self.text is not None)
        ):
            raise ValueError("invalid content part")
        return self


class ModelMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[ContentPart] | None = None
    tool_calls: list[ToolCall] | None = Field(default=None, max_length=16)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def valid_message(self):
        if isinstance(self.content, str) and len(self.content) > 32768:
            raise ValueError("message too large")
        if isinstance(self.content, list) and (self.role != "user" or len(self.content) > 5):
            raise ValueError("multimodal content only in selected user input")
        if (self.tool_calls and self.role != "assistant") or (
            (self.role == "tool") != bool(self.tool_call_id)
        ):
            raise ValueError("invalid tool message")
        if self.content is None and not self.tool_calls:
            raise ValueError("empty message")
        return self


class ProcessedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)
    processed_context: str | None = None
    # Only current task, explicitly selected context and this task's tool rounds.
    messages: list[ModelMessage] | None = Field(default=None, min_length=1, max_length=64)
    tools: list[ToolDefinition] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def bounded_round(self):
        import json

        if len(json.dumps(self.model_dump(exclude_none=True)).encode()) > 8_500_000:
            raise ValueError("task payload too large")
        if self.messages:
            pending = set()
            for message in self.messages:
                if message.tool_calls:
                    if pending:
                        raise ValueError("unanswered tool call")
                    for call in message.tool_calls:
                        if call.id in pending:
                            raise ValueError("duplicate tool call")
                        pending.add(call.id)
                elif message.role == "tool":
                    if message.tool_call_id not in pending:
                        raise ValueError("unmatched tool result")
                    pending.remove(message.tool_call_id)
                elif pending:
                    raise ValueError("unanswered tool call")
            if pending:
                raise ValueError("unanswered tool call")
        names = [tool.function.name for tool in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("duplicate tool definition")
        return self


class GatewayRequestV1(BaseModel):
    """Draft gateway.v1 request. Only processed current-task content is accepted."""

    model_config = ConfigDict(extra="forbid")

    protocol_version: Literal["gateway.v1"] = "gateway.v1"
    task_id: UUID
    call_id: UUID
    session_ref: str = Field(min_length=1)
    model_policy_version: str = Field(min_length=1)
    capability: CapabilityDeclaration
    source: Literal["text", "file", "public-web", "staff-bot"]
    payload: ProcessedPayload
    # New clients omit this; an old client's assertion never selects the rules.
    redaction_policy_version: str | None = Field(default=None, min_length=1)


class TokenUsage(BaseModel):
    model_config = ConfigDict(strict=True)

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    @model_validator(mode="after")
    def check_total(self):
        if self.prompt_tokens + self.completion_tokens != self.total_tokens:
            raise ValueError("inconsistent token total")
        return self


class GatewayResponseV1(BaseModel):
    protocol_version: Literal["gateway.v1"] = "gateway.v1"
    task_id: UUID
    call_id: UUID
    state: TaskState
    diagnostic_code: str | None = None
    redaction_status: Literal["not-started", "passed", "blocked"] = "not-started"
    quota_status: Literal["not-reserved", "reserved", "rejected", "pending"] = "not-reserved"
    usage_status: Literal["unknown", "pending", "reconciled"] = "unknown"
    fee_status: Literal["unknown", "pending", "reconciled"] = "unknown"
    output_chunk: str | None = None
    tool_calls: list[ToolCall] | None = None
    finish_reason: Literal["stop", "tool_calls", "length"] | None = None
    image_status: Literal["not-present", "authorized-unredacted"] = "not-present"
