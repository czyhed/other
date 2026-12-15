"""Release preflight for price-only JSON arrays. Never load application settings."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from pydantic import TypeAdapter

from ajazz_workbench.contracts.usage import PriceSchedule


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def _load(path: Path):
    if path.suffix != ".json" or path.resolve().suffix != ".json" or not path.is_file():
        raise ValueError("Expected a price-only JSON file")
    data = json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
    rows = TypeAdapter(PriceSchedule).validate_python(data)
    return {(r.model_id, r.version): r for r in rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    baseline = parser.add_mutually_exclusive_group(required=True)
    baseline.add_argument("--previous", type=Path, help="Previously approved JSON price array")
    baseline.add_argument("--initialize", action="store_true", help="First rollout; no prior rates")
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()

    def reject(reason: str) -> NoReturn:
        parser.exit(1, reason + "\n")

    try:
        previous = {} if args.initialize else _load(args.previous)
        candidate = _load(args.candidate)
    except (OSError, ValueError, RecursionError):
        reject("Invalid or unavailable price-only file; continuity not verified")
    if any(candidate.get(key) != row for key, row in previous.items()):
        reject("Previously approved price definition removed or modified")
    latest = {}
    for row in previous.values():
        latest[row.model_id] = max(row.effective_at, latest.get(row.model_id, row.effective_at))
    new = candidate.keys() - previous.keys()
    now = datetime.now(UTC)
    for key in new:
        row = candidate[key]
        if row.effective_at <= max(now, latest.get(row.model_id, now)):
            reject("New price must start in the future, after the last approved version")
    mode = (
        "First initialization; no historical continuity asserted"
        if args.initialize
        else "Continuity verified"
    )
    print(f"{mode}: {len(previous)} retained, {len(new)} added")


if __name__ == "__main__":
    main()
