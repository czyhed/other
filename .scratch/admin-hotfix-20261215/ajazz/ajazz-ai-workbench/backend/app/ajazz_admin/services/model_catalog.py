"""Required admin choices; only observed exact gateway IDs are selectable.

The optional CLI checks a sanitized /v1/models snapshot offline. It never reads
credentials, queries a provider, publishes policy, or changes employee grants.
"""

import argparse
import json
from collections.abc import Iterable
from pathlib import Path

from ajazz_workbench.contracts.model_access import (
    REQUIRED_MODEL_NAMES,
    RequiredModelBindings,
    gateway_model_name,
)
from pydantic import TypeAdapter

from ajazz_admin.contracts.model_access import RequiredModel


def required_model_catalog(
    model_ids: Iterable[str], configured: tuple[str, ...] | None = None,
) -> tuple[RequiredModel, ...] | None:
    if configured == ():
        return None
    bindings = {gateway_model_name(model): model for model in configured or () if "/" in model}
    routes: dict[str, list[str]] = {}
    for model_id in model_ids:
        name = gateway_model_name(model_id)
        if name in REQUIRED_MODEL_NAMES and (name not in bindings or model_id == bindings[name]):
            routes.setdefault(name, []).append(model_id)
    result = []
    for name in REQUIRED_MODEL_NAMES:
        matches = routes.get(name, [])
        result.append(RequiredModel(
            name=name, model_id=matches[0] if len(matches) == 1 else None,
            status="available" if len(matches) == 1 else "ambiguous" if matches else "missing",
        ))
    return tuple(result)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path, help="Sanitized gateway JSON containing data[].id")
    parser.add_argument("--required", type=Path, help="Optional JSON array of exact names or full IDs")
    args = parser.parse_args()
    # Validate only public fields and never print an input document or parsing exception.
    try:
        doc = json.loads(args.catalog.read_text())
        ids = [entry["id"] for entry in doc["data"]]
        if not all(isinstance(value, str) and value for value in ids) or len(set(ids)) != len(ids):
            raise ValueError
        bindings = (TypeAdapter(RequiredModelBindings).validate_json(args.required.read_bytes())
                    if args.required else None)
        entries = required_model_catalog(ids, bindings)
        if not entries:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(2, "Invalid public catalog or required-model list.\n")
    complete = all(entry.status == "available" for entry in entries)
    result = {"complete": complete, "required_models": [entry.model_dump() for entry in entries]}
    if complete:
        mapping = {}
        for entry in entries:
            provider, separator, model = entry.model_id.partition("/")
            if not separator or not provider or not model:
                result["complete"] = False
                result["mapping_error"] = "Exact provider/model IDs are required for monitoring"
                break
            mapping.setdefault(provider, []).append(model)
        else:
            result["monitor_public_models"] = mapping
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
