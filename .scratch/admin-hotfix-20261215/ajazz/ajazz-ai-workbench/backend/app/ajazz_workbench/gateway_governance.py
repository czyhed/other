"""Local glossary parsing and text evaluation for both admission and admin tests."""

import csv
import re
from heapq import merge

from ajazz_workbench.contracts.gateway_governance import (
    Glossary,
    GlossaryReplace,
    GovernancePolicy,
    GovernanceResult,
    TextField,
)


def parse_glossary(upload: GlossaryReplace) -> Glossary:
    if len(upload.content.encode("utf-8")) > 64 * 1024 or "�" in upload.content:
        raise ValueError("Invalid glossary document")
    terms: dict[str, None] = {}
    first = True
    for line in upload.content.removeprefix("﻿").splitlines():
        if not line.strip():
            continue
        if upload.format == "csv":
            # One physical line per term; csv.reader alone accepts stray unquoted quotes.
            if '"' in line and not line.startswith('"'):
                raise ValueError("Invalid CSV quoting")
            try:
                (line,) = next(csv.reader([line], strict=True))
            except csv.Error:
                raise ValueError("Invalid CSV record") from None
        term = line.strip()
        if not term:
            continue
        header = first and upload.format == "csv" and term == "术语"
        first = False
        if not header:
            terms[term] = None
            if len(terms) > 500:
                raise ValueError("Too many terms")
    return Glossary(name=upload.name, terms=list(terms), enabled=upload.enabled)


_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
_RULES = {
    "email": re.compile(
        r"(?<![a-z0-9._%+\-])[a-z0-9._%+\-]{1,64}@(?:[a-z0-9\-]{1,63}\.)+[a-z]{2,63}(?![a-z0-9\-])",
        re.IGNORECASE | re.ASCII,
    ),
    "phone": re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])"),
    "identity": re.compile(r"(?<![0-9])[0-9]{17}[0-9Xx](?![0-9])"),
    "bank_card": re.compile(r"(?<![0-9])[0-9]{13,19}(?![0-9])"),
    "secret": re.compile(
        r"(?<![a-z0-9])(?:sk[-_][a-z0-9._-]{6,}|bearer\s+[a-z0-9._~+/=-]+|"
        r"""(?:api[-_]?key|token|secret|pass(?:word|wd))["']?\s*[:=]\s*["']?[^\s"',;{}，。]+)""",
        re.IGNORECASE | re.ASCII,
    ),
    "ipv4": re.compile(rf"(?<![0-9.])(?:{_OCTET}\.){{3}}{_OCTET}(?![0-9]|\.[0-9])"),
}


def apply_text(policy: GovernancePolicy, field: TextField, text: str) -> GovernanceResult:
    redaction = policy.redaction
    glossary = policy.glossary
    selected = field in redaction.fields
    if selected and glossary and glossary.enabled:
        hits = sum(text.count(term) for term in glossary.terms)
        if hits:
            return GovernanceResult(disposition="blocked", preview=None, hit_count=hits)
    if selected and redaction.enabled:
        # Match the original text once per kind. Merge overlapping spans (ID/card, secret/email)
        # rather than exposing a suffix or applying another rule to the configured replacement.
        matches = merge(
            *(_RULES[kind].finditer(text) for kind in redaction.kinds), key=lambda m: m.start()
        )
        parts = []
        end = hits = 0
        for match in matches:
            if match.start() >= end:
                parts.extend((text[end : match.start()], redaction.replacement))
                hits += 1
            end = max(end, match.end())
        if hits:
            parts.append(text[end:])
            return GovernanceResult(disposition="masked", preview="".join(parts), hit_count=hits)
    return GovernanceResult(disposition="passed", preview=text, hit_count=0)
