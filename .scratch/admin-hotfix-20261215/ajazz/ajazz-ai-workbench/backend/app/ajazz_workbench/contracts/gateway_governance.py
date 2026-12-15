"""Closed governance contracts. The stored glossary never crosses the admin API."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

TextField = Literal["message", "system", "tool"]
Kind = Literal["email", "phone", "identity", "bank_card", "secret", "ipv4"]
Disposition = Literal["passed", "masked", "blocked"]
Revision = Annotated[int, Field(ge=0, le=2**53 - 1)]
DocumentName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
Term = Annotated[str, StringConstraints(min_length=1, max_length=80)]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Redaction(_Contract):
    enabled: bool
    fields: list[TextField] = Field(max_length=3)
    kinds: list[Kind] = Field(max_length=6)
    replacement: str = Field(min_length=1, max_length=80)

    @field_validator("fields", "kinds")
    @classmethod
    def unique(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Duplicate selection")
        return values

    @field_validator("replacement")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip() or not value.isprintable():
            raise ValueError("Invalid replacement")
        return value


class Protection(_Contract):
    requests_per_minute: int | None = Field(ge=1, le=600)
    timeout_seconds: int | None = Field(ge=1, le=120)
    connect_retries: int = Field(ge=0, le=2)


class Glossary(_Contract):
    name: DocumentName
    enabled: bool
    terms: list[Term] = Field(min_length=1, max_length=500, repr=False)

    @field_validator("terms")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        if len(set(terms)) != len(terms) or any(
            term.strip() != term or not term.isprintable() for term in terms
        ):
            raise ValueError("Invalid terms")
        return terms


class GovernancePolicy(_Contract):
    revision: Revision
    redaction: Redaction
    glossary: Glossary | None
    protection: Protection

    @classmethod
    def baseline(cls) -> "GovernancePolicy":
        return cls(
            revision=0,
            redaction=Redaction(
                enabled=False,
                fields=["message", "system", "tool"],
                kinds=["email", "phone", "identity", "bank_card", "secret", "ipv4"],
                replacement="[REDACTED]",
            ),
            glossary=None,
            protection=Protection(
                requests_per_minute=None, timeout_seconds=None, connect_retries=0
            ),
        )


class GlossaryView(_Contract):
    name: str
    enabled: bool
    count: int


class PolicyView(_Contract):
    revision: Revision
    redaction: Redaction
    glossary: GlossaryView | None
    protection: Protection

    @classmethod
    def of(cls, policy: GovernancePolicy) -> "PolicyView":
        glossary = policy.glossary
        return cls(
            revision=policy.revision,
            redaction=policy.redaction,
            protection=policy.protection,
            glossary=GlossaryView(
                name=glossary.name, enabled=glossary.enabled, count=len(glossary.terms)
            )
            if glossary
            else None,
        )


class _RevisionCheck(_Contract):
    expected_revision: Revision


class RedactionUpdate(_RevisionCheck):
    redaction: Redaction


class ProtectionUpdate(_RevisionCheck):
    protection: Protection


class GlossaryReplace(_RevisionCheck):
    action: Literal["replace"]
    name: DocumentName
    format: Literal["csv", "txt"]
    content: str = Field(max_length=65536, repr=False)
    enabled: bool


class GlossaryAction(_RevisionCheck):
    action: Literal["enable", "disable", "remove"]


class GovernanceTest(_RevisionCheck):
    field: TextField
    text: str = Field(min_length=1, max_length=8000, repr=False)


class GovernanceResult(_Contract):
    disposition: Disposition
    hit_count: int = Field(ge=0)
    preview: str | None = Field(repr=False)


class TestView(GovernanceResult):
    revision: Revision


class GovernanceEvent(_Contract):
    action: Literal[
        "redaction",
        "protection",
        "glossary_replace",
        "glossary_enable",
        "glossary_disable",
        "glossary_remove",
        "test",
    ]
    actor: UUID
    revision: Revision
    outcome: Literal["saved", "passed", "masked", "blocked"]
    occurred_at: datetime
    hit_count: int | None = Field(default=None, ge=0)


class GovernanceEvents(_Contract):
    items: list[GovernanceEvent]
