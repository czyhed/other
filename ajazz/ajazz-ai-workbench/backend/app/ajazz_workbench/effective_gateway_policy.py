"""Confirmed department policy shared by model discovery and call admission."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

LiteralTerm = Annotated[str, StringConstraints(min_length=1, max_length=256)]


class EffectivePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model_ids: list[str]
    redaction_version: str = Field(min_length=1)
    mask_literals: list[LiteralTerm] = Field(min_length=1, max_length=64)

    @field_validator("model_ids", mode="before")
    @classmethod
    def decode_empty_redis_array(cls, model_ids):
        # Redis Lua cjson re-encodes an empty configured model list as {}.
        return [] if model_ids == {} else model_ids
