"""Dedicated Magpie monitor views. Unknown data is never silently treated as zero."""

import asyncio
import re
from datetime import UTC, datetime, time, timedelta
from math import fsum

from ajazz_workbench.config import Settings

from ajazz_admin.adapters.magpie_admin import (
    MonitorUnavailable,
    NativeReader,
    channel_models,
    dedicated_origin,
    usage,
    via_socket,
    web_read,
)
from ajazz_admin.adapters.monitor_socket import projected
from ajazz_admin.contracts.gateway_overview import (
    JS_NUMBER_LIMIT,
    Channel,
    Channels,
    DisplayCny,
    Metrics,
    ModelUsage,
    Overview,
    Period,
    Point,
    Pricing,
    Quality,
)


async def _verified_channels(cfg: Settings) -> tuple[dict[str, list[str]], bool]:
    try:
        return await asyncio.to_thread(
            channel_models, cfg.magpie_monitor_providers_file, cfg.magpie_monitor_public_models
        )
    except (OSError, TypeError, ValueError, RecursionError):
        return {}, False


async def read_channels(cfg: Settings, enterprise: str) -> Channels:
    if via_socket(cfg):
        try:
            return await projected(cfg, enterprise, "channels", {}, Channels)
        except MonitorUnavailable as exc:
            return Channels(reason=str(exc))
    if not dedicated_origin(cfg, enterprise):
        return Channels(reason="scope_unverified")
    verified, complete = await _verified_channels(cfg)
    if not verified:
        return Channels(scope="dedicated", reason="mapping_unavailable")
    return Channels(
        scope="dedicated",
        state="available" if complete else "partial",
        read_at=datetime.now(UTC),
        reason=None if complete else "mapping_incomplete",
        channels=[Channel(id=k, models=v) for k, v in verified.items()],
    )


_WINDOWS = {"today": ("hour", 24), "7d": ("day", 7), "30d": ("day", 30)}
_STAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-5][0-9])"
)


def _timestamp(raw: object) -> datetime | None:
    if isinstance(raw, str) and _STAMP.fullmatch(raw):
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            pass
    return None


def _counter(value: object) -> int | None:
    # In particular False, -1, floats and JS-unsafe integers aren't real counters.
    return value if type(value) is int and 0 <= value < JS_NUMBER_LIMIT else None


def _cost(value: object) -> int | float | None:
    return value if type(value) in (int, float) and 0 <= value < JS_NUMBER_LIMIT else None


def _pricing_amounts(row: dict) -> dict[str, int | float | None]:
    return {
        "cost_usd": _cost(row.get("cost")),
        # Magpie counts unpriced attempts, including retries excluded from calls.
        "unpriced_calls": _counter(row.get("unpriced")),
    }


def _counts(row: dict) -> dict[str, int | None]:
    return {
        "calls": _counter(row.get("calls")),
        "input_tokens": _counter(row.get("input")),
        "output_tokens": _counter(row.get("output")),
    }


def _quality(data: dict, metrics: Metrics) -> Quality:
    calls, errors, canceled = metrics.calls, metrics.errors, _counter(data.get("canceled"))
    timed, ttft_ms = _counter(data.get("timed")), _counter(data.get("ttft_ms"))
    # Missing canceled is not evidence of zero. Errors and cancellations are distinct.
    success = None
    if calls and errors is not None and canceled is not None and errors + canceled <= calls:
        success = (calls - errors - canceled) * 100 / calls
    if calls is None or timed is None or timed > calls:
        timed = None
    return Quality(
        success_percent=success,
        timed_calls=timed,
        mean_ttft_ms=ttft_ms / timed if timed and ttft_ms is not None else None,
    )


def _point(stamp: datetime, row: dict) -> Point:
    return Point(time=stamp.isoformat(), **_counts(row), **_pricing_amounts(row))


def _fixed_series(rows: object, since: datetime, step: timedelta, size: int) -> list[Point]:
    expected = {since + n * step for n in range(size)}
    points: dict[datetime, Point] = {}
    if isinstance(rows, list) and len(rows) <= size:
        for row in rows:
            stamp = _timestamp(row.get("time")) if isinstance(row, dict) else None
            if stamp not in expected or stamp in points:
                return []
            points[stamp] = _point(stamp, row)
    return [points[t] for t in sorted(points)]


def _all_series(
    rows: object, since: datetime, now: datetime, stride: int
) -> tuple[list[Point], bool]:
    points: dict[int, Point] = {}
    last = since
    if isinstance(rows, list):
        for row in rows:
            stamp = _timestamp(row.get("time")) if isinstance(row, dict) else None
            if stamp is None or stamp.time() != time.min or stamp > now:
                return [], False
            # Source calendar days stay aligned when midnight's UTC offset changes.
            days = (stamp.date() - since.date()).days
            if days < 0 or days % stride or days in points or (days == 0 and stamp != since):
                return [], False
            points[days] = _point(stamp, row)
            if stamp.date() > last.date():
                last = stamp
    local_today = now.astimezone(last.tzinfo).date()
    size = (local_today - since.date()).days // stride + 1
    return [points[day] for day in sorted(points)], len(points) == size


def _overview(data: dict, period: Period, now: datetime) -> Overview:
    bucket = data.get("bucket")
    since = _timestamp(data.get("since"))
    if data.get("period") != period or since is None:
        raise MonitorUnavailable("invalid_window")
    if since.time() != time.min:
        raise MonitorUnavailable("stale_window")

    rows = data.get("series")
    # An ambiguous trend is dropped independently of the window totals. Gaps stay gaps.
    if period == "all":
        if bucket not in ("day", "week") or (bucket == "week" and since.weekday() != 0):
            raise MonitorUnavailable("invalid_window")
        if since > now:
            raise MonitorUnavailable("stale_window")
        series, trend_complete = _all_series(rows, since, now, 7 if bucket == "week" else 1)
    else:
        expected_bucket, size = _WINDOWS[period]
        if bucket != expected_bucket:
            raise MonitorUnavailable("invalid_window")
        start_date = now.astimezone(since.tzinfo).date() - timedelta(
            days=0 if bucket == "hour" else size - 1
        )
        if since.date() != start_date:
            raise MonitorUnavailable("stale_window")
        step = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
        series = _fixed_series(rows, since, step, size)
        trend_complete = len(series) == size

    metrics = Metrics(**_counts(data), errors=_counter(data.get("errors")))
    metric_counts = metrics.model_dump().values()
    point_counts = [(point.calls, point.input_tokens, point.output_tokens) for point in series]
    if all(v is None for v in metric_counts) and not any(
        any(v is not None for v in counts) for counts in point_counts
    ):
        raise MonitorUnavailable("invalid_response")
    complete = (
        trend_complete and None not in metric_counts and all(None not in c for c in point_counts)
    )
    return Overview(
        period=period,
        bucket=bucket,
        since=since.isoformat(),
        read_at=now,
        state="available" if complete else "partial",
        scope="dedicated",
        reason=None if complete else "incomplete_data",
        metrics=metrics,
        pricing=Pricing(**_pricing_amounts(data)),
        series=series,
        quality=_quality(data, metrics),
    )


def _model_usage(rows: list, verified: dict[str, list[str]]) -> tuple[list[ModelUsage], bool]:
    # Use IDs from the static mapping. Raw group IDs and metadata never leave this view.
    pairs = {(provider, model): model for provider, models in verified.items() for model in models}
    groups: dict[str, list[dict[str, int | float | None]]] = {}
    seen: set[tuple[str, str, str]] = set()
    ambiguous: set[str] = set()
    attributable = True
    for row in rows:
        if not isinstance(row, dict):
            attributable = False
            continue
        provider, model, host = row.get("provider"), row.get("model"), row.get("host", "")
        if not all(isinstance(v, str) for v in (provider, model, host)):
            attributable = False
            continue
        public_id = pairs.get((provider, model))
        if public_id is None:
            attributable = False
            continue
        # Magpie can split the same provider/model across hosts, each with its own totals.
        key = (provider, model, host)
        if key in seen:
            ambiguous.add(public_id)
            continue
        seen.add(key)
        groups.setdefault(public_id, []).append(_counts(row) | _pricing_amounts(row))

    models = []
    for public_id in sorted(groups.keys() - ambiguous):
        parts = groups[public_id]
        totals = {}
        for field in parts[0]:
            values = [part[field] for part in parts if part[field] is not None]
            if len(values) != len(parts):
                totals[field] = None
            elif field == "cost_usd":
                totals[field] = _cost(fsum(values))
            else:
                totals[field] = _counter(sum(values))
        models.append(ModelUsage(id=public_id, **totals))
    return models, attributable and not ambiguous


async def _display_cny(cfg: NativeReader, enterprise: str) -> DisplayCny | None:
    # Leave time for the socket response even if the optional preference read stalls.
    try:
        async with asyncio.timeout(0.5):
            prefs = await web_read(cfg, enterprise, "settings", {}, 2**20)
    except (MonitorUnavailable, TimeoutError):
        return None
    unit = prefs.get("currency")
    if unit == "provider":
        unit = prefs.get("totalCurrency")
    if unit != "cny":
        return None
    fx = prefs.get("fx")
    if not isinstance(fx, dict):
        fx = {}
    return DisplayCny(rate=_cost(fx.get("rate")) or None, stale=fx.get("stale") is True)


async def read_overview(cfg: Settings, enterprise: str, period: Period) -> Overview:
    try:
        if via_socket(cfg):
            return await projected(cfg, enterprise, "overview", {"period": period}, Overview)
        data = await usage(cfg, enterprise, period)
        view = _overview(data, period, datetime.now(UTC))
        if isinstance(cfg, NativeReader) and view.state != "unavailable":
            view.display_cny = await _display_cny(cfg, enterprise)
        if isinstance(rows := data.get("models"), list) and rows:
            verified, complete = await _verified_channels(cfg)
            if verified:
                view.models, attributable = _model_usage(rows, verified)
                # read_at is our clock, not proof of the exclusive source cutoff.
                until = _timestamp(data.get("until_exclusive"))
                # A truncated or top-N breakdown is not evidence for a whole model.
                calls = [m.calls for m in view.models]
                if (
                    complete and attributable and until and None not in calls
                    and sum(calls) == view.metrics.calls
                    and datetime.fromisoformat(view.since) < until <= view.read_at
                ):
                    view.verified_until_exclusive = until
        return view
    except MonitorUnavailable as exc:
        reason = str(exc)
        return Overview(
            period=period,
            reason=reason,
            scope="unverified" if reason == "scope_unverified" else "dedicated",
        )
