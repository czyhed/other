"""Employee tool requests. No caller-supplied identity, provider, headers or credentials."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchArguments(_Fields):
    query: Annotated[str, Field(min_length=1, max_length=1000)]
    limit: Annotated[int, Field(ge=1, le=10)] = 5


class ExtractArguments(_Fields):
    urls: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=4096)]], Field(min_length=1, max_length=5)
    ]
    format: Literal["text"] = "text"
    char_limit: Annotated[int, Field(ge=1, le=20000)] = 12000


class SearchCall(_Fields):
    operation: Literal["web_search"]
    arguments: SearchArguments


class ExtractCall(_Fields):
    operation: Literal["web_extract"]
    arguments: ExtractArguments


web_call = TypeAdapter(Annotated[SearchCall | ExtractCall, Field(discriminator="operation")])
