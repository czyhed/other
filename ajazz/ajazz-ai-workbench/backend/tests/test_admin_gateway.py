"""Dedicated desktop monitor. No personal Magpie, external provider or inference credential."""

import asyncio
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from ajazz_admin.services import gateway_overview
from ajazz_workbench.config import get_settings
from ajazz_workbench.main import api
from test_admin import client, login
from test_admin import deployment as deployment  # noqa: PLC0414 -- pytest fixture


@pytest.fixture
async def monitor(deployment, monkeypatch, tmp_path):
    cfg, _, _ = deployment
    file = tmp_path / "providers.json"
    file.write_text(
        json.dumps(
            {
                "providers": [
                    {
                        "id": "fixture",
                        "models": ["a", "private-model"],
                        "listOff": True,
                        "key": "never-return-this",
                        "chat": "http://private.invalid",
                    }
                ],
                "noAutoGroups": True,
            }
        )
    )
    file.chmod(0o600)
    fields = {
        "app_env": "development",
        "magpie_monitor_origin": "http://127.0.0.1:43876",
        "magpie_monitor_enterprise_id": cfg.admin_enterprise_id,
        "magpie_monitor_providers_file": str(file),
        "magpie_monitor_public_models": '{"fixture":["a"]}',
    }

    def configure(**changes):
        # Construct Settings normally; exercise the same raw values operators supply via env.
        settings = type(cfg)(_env_file=None, **(cfg.model_dump() | fields | changes))
        monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: settings)

    configure()
    async with client() as http:
        assert (await login(http)).status_code == 200
        yield http, configure, file


async def test_monitor_requires_existing_admin_session(deployment):
    async with client() as http:
        for path in ("overview", "gateway/channels"):
            result = await http.get(path, headers={"Authorization": "Bearer workbench-only"})
            assert result.status_code == 401
            assert result.headers["cache-control"] == "no-store"


async def test_shared_instance_without_scope_returns_unavailable(monitor):
    http, configure, _ = monitor
    for change in (
        {"magpie_monitor_enterprise_id": ""},
        {"magpie_monitor_enterprise_id": "other"},
        {"app_env": "production"},
        {"magpie_monitor_origin": ""},
        {"magpie_monitor_origin": "http://other.invalid:12345"},
        {"magpie_monitor_origin": "http://127.0.0.1:12345/v1"},
    ):
        configure(**change)
        for path in ("overview?period=30d", "gateway/channels"):
            result = await http.get(path)
            assert result.status_code == 200
            view = result.json()
            assert view["state"] == "unavailable" and view["scope"] == "unverified"
            assert view["read_at"] is None and view["reason"]
            if "overview" in path:
                assert view["metrics"] == {
                    "calls": None,
                    "errors": None,
                    "input_tokens": None,
                    "output_tokens": None,
                }
                assert view["pricing"] == {
                    "currency": "USD",
                    "cost_usd": None,
                    "unpriced_calls": None,
                }
                assert view["period"] == "30d" and view["series"] == []
                assert view["bucket"] is None and view["since"] is None
            else:
                assert view["channels"] == []


async def test_channels_expose_only_configured_pairs(monitor):
    http, configure, _ = monitor
    for allow, state in [
        ('{"fixture":["a"]}', "available"),
        ('{"fixture":["a","gone"]}', "partial"),
    ]:
        configure(magpie_monitor_public_models=allow)
        result = await http.get("gateway/channels")
        assert result.status_code == 200
        view = result.json()
        assert view == {
            "state": state,
            "scope": "dedicated",
            "read_at": view["read_at"],
            "channels": [{"id": "fixture", "models": ["a"]}],
            "reason": view["reason"],
        }
        assert view["read_at"] and (view["reason"] is None) == (state == "available")
        assert "private" not in result.text and "never-return" not in result.text


async def test_no_channels_from_unknown_or_unsafe_sources(monitor):
    http, configure, file = monitor
    original = file.read_text()
    for text in (
        "[",
        original.replace("true", "1"),
        original.replace('"listOff": true', '"listOff": false'),
        original.replace('"noAutoGroups": true', '"noAutoGroups": false'),
    ):
        file.write_text(text)
        view = (await http.get("gateway/channels")).json()
        assert view["state"] == "unavailable" and view["channels"] == []
    file.write_text(original)
    file.chmod(0o644)
    assert (await http.get("gateway/channels")).json()["state"] == "unavailable"
    file.chmod(0o600)
    for allow in ("", "[]", "{broken", '{"not-present":["private-model"]}'):
        configure(magpie_monitor_public_models=allow)
        view = (await http.get("gateway/channels")).json()
        assert view["state"] == "unavailable" and view["channels"] == []


# Sunday just before UTC midnight is already Monday on the desktop (UTC+8).
OVERVIEW_NOW = datetime(2026, 1, 4, 23, 59, 59, tzinfo=UTC)


def desktop_usage(period, *, zero=False, days_old=0):
    # Sanitized v0.1.5697 shape: window starts at desktop-local midnight, and
    # all 24 hourly buckets are present even when later buckets are still empty.
    midnight = OVERVIEW_NOW.astimezone(timezone(timedelta(hours=8))).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) - timedelta(days=days_old)
    n = {"today": 24, "7d": 7, "30d": 30}[period]
    today = period == "today"
    since = midnight if today else midnight - timedelta(days=n - 1)
    counts = {"calls": 0, "errors": 0, "input": 0, "output": 0}
    total = counts if zero else {"calls": 3, "errors": 1, "input": 7001, "output": 23}
    series = [
        dict(
            time=(since + (timedelta(hours=i) if today else timedelta(days=i))).isoformat(),
            label="private label",
            **(total if i == 0 else counts),
        )
        for i in range(n)
    ]
    return dict(
        period=period,
        bucket="hour" if today else "day",
        since=since.isoformat(),
        series=series,
        **total,
        path="/private/never-return",
        accounts=["private account"],
    )


@pytest.fixture
async def desktop(monitor, monkeypatch):
    class OverviewClock(datetime):
        @staticmethod
        def now(tz):
            return OVERVIEW_NOW.astimezone(tz)

    monkeypatch.setattr(gateway_overview, "datetime", OverviewClock)
    http, configure, _ = monitor
    requests = []
    response = {}

    async def respond(reader, writer):
        try:
            requests.append((await reader.readuntil(b"\r\n\r\n")).decode("ascii"))
            body = response["body"]
            writer.write(
                (
                    f"HTTP/1.1 {response['status']}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n{response['headers']}\r\n"
                ).encode()
            )
            if not response["stall"]:
                writer.write(body)
            await writer.drain()
            if response["stall"]:
                await reader.read(1)  # wait for the client's deadline/close
        finally:
            writer.close()
            await writer.wait_closed()

    listener = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = listener.sockets[0].getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    configure(magpie_monitor_origin=origin)

    def serve(body, status="200 OK", headers="", stall=False):
        response.update(
            body=body if isinstance(body, bytes) else json.dumps(body).encode(),
            status=status,
            headers=headers,
            stall=stall,
        )

    async with listener:
        yield http, serve, requests, origin


@pytest.mark.parametrize("period", ["today", "7d", "30d"])
async def test_verified_window_and_units(desktop, period):
    http, serve, requests, _ = desktop
    for zero in [False, True]:
        fixture = desktop_usage(period, zero=zero)
        serve(fixture)
        result = await http.get(
            "overview", params={"period": period}, headers={"Authorization": "Bearer private"}
        )
        assert result.status_code == 200
        read = result.json()
        metrics = (
            {"calls": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0}
            if zero
            else {"calls": 3, "errors": 1, "input_tokens": 7001, "output_tokens": 23}
        )
        assert read == {
            "state": "available",
            "scope": "dedicated",
            "period": period,
            "bucket": fixture["bucket"],
            "since": fixture["since"],
            "read_at": read["read_at"],
            "metrics": metrics,
            "display_cny": None,
            "pricing": {"currency": "USD", "cost_usd": None, "unpriced_calls": None},
            "series": read["series"],
            "models": [],
            "reason": None,
            "quality": {"success_percent": None, "mean_ttft_ms": None, "timed_calls": None},
        }
        assert datetime.fromisoformat(read["read_at"]) == OVERVIEW_NOW
        assert len(read["series"]) == len(fixture["series"])
        assert read["series"][0] == {
            "time": fixture["since"],
            "calls": metrics["calls"],
            "input_tokens": metrics["input_tokens"],
            "output_tokens": metrics["output_tokens"],
            "cost_usd": None,
            "unpriced_calls": None,
        }
        assert "private" not in result.text
    assert len(requests) == 2
    for req in requests:
        assert req.startswith(f"GET /v1/magpie/usage?period={period} HTTP/1.1\r\n")
        assert "authorization:" not in req.lower() and "cookie:" not in req.lower()


@pytest.mark.parametrize(
    ("extra", "success", "mean", "samples"),
    [
        ({"calls": 7, "errors": 0, "timed": 3, "ttft_ms": 13}, None, 13 / 3, 3),
        ({"calls": 5, "errors": 1, "canceled": 2, "timed": 2, "ttft_ms": 42}, 40, 21, 2),
        ({"calls": 3, "errors": 0, "canceled": 0, "timed": 0, "ttft_ms": 0}, 100, None, 0),
        ({"calls": 0, "errors": 0, "canceled": 0}, None, None, None),
        ({"calls": 5, "errors": 4, "canceled": 2, "timed": 6, "ttft_ms": 12}, None, None, None),
        ({"calls": 3, "errors": 0, "canceled": False, "timed": 2, "ttft_ms": -1}, None, None, 2),
        ({"calls": 3, "errors": 0, "timed": True, "ttft_ms": 12}, None, None, None),
    ],
)
async def test_only_evidenced_quality_and_first_token_units(desktop, extra, success, mean, samples):
    http, serve, _, _ = desktop
    fixture = desktop_usage("7d") | extra
    fixture["series"][0]["calls"] = extra["calls"]
    serve(fixture)
    view = (await http.get("overview")).json()
    assert view["state"] == "available"
    assert view["quality"] == {
        "success_percent": success,
        "mean_ttft_ms": mean,
        "timed_calls": samples,
    }


@pytest.mark.parametrize(
    ("cost", "unpriced", "expected_cost", "expected_unpriced"),
    [
        (0, 0, 0, 0),
        (0, 3, 0, 3),
        (0.0001234567890123456, 1, 0.0001234567890123456, 1),
        (0.00516, 4, 0.00516, 4),  # Retried attempts can outnumber completed calls.
        (2**53 - 1, 2**53 - 1, 2**53 - 1, 2**53 - 1),
        (True, False, None, None),
        (float("nan"), float("nan"), None, None),
        (float("inf"), float("inf"), None, None),
        (-0.01, -1, None, None),
        (2**53, 2**53, None, None),
        ("0.00516", "1", None, None),
        (0.00516, 1.0, 0.00516, None),
        (None, 1, None, 1),
    ],
)
async def test_overview_preserves_magpie_priced_subtotal_and_unpriced_attempts(
    desktop, cost, unpriced, expected_cost, expected_unpriced
):
    http, serve, _, _ = desktop
    fixture = desktop_usage("7d") | {"cost": cost, "unpriced": unpriced, "credits": 77}
    fixture["series"][0].update(cost=cost, unpriced=unpriced, credits=77)
    fixture["series"][1].update(cost=0, unpriced=0)
    serve(fixture)
    result = await http.get("overview")
    assert result.status_code == 200
    view = result.json()
    assert view["state"] == "available" and view["scope"] == "dedicated"
    assert view["pricing"] == {
        "currency": "USD",
        "cost_usd": expected_cost,
        "unpriced_calls": expected_unpriced,
    }
    assert view["series"][0] == {
        "time": fixture["since"],
        "calls": 3,
        "input_tokens": 7001,
        "output_tokens": 23,
        "cost_usd": expected_cost,
        "unpriced_calls": expected_unpriced,
    }
    assert view["series"][1]["cost_usd"] == 0 and view["series"][1]["unpriced_calls"] == 0
    assert view["series"][2]["cost_usd"] is None and view["series"][2]["unpriced_calls"] is None
    assert "private" not in result.text and "credits" not in result.text


async def test_pricing_alone_does_not_make_core_usage_available(desktop):
    http, serve, _, _ = desktop
    fixture = desktop_usage("7d")
    fixture["series"] = [{"time": fixture["since"], "cost": 0.00516, "unpriced": 1}]
    serve({k: fixture[k] for k in ("period", "bucket", "since", "series")} | {"cost": 0.00516})
    view = (await http.get("overview")).json()
    assert view["state"] == "unavailable" and view["reason"] == "invalid_response"
    assert view["series"] == []
    assert view["pricing"] == {"currency": "USD", "cost_usd": None, "unpriced_calls": None}


def all_usage(days=0, *, weekly=False):
    today = OVERVIEW_NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=days)
    if weekly:
        start -= timedelta(days=start.weekday())
    step = 7 if weekly else 1
    counts = {"calls": 0, "errors": 0, "input": 0, "output": 0, "cost": 0, "unpriced": 0}
    return {
        **counts,
        "period": "all",
        "bucket": "week" if weekly else "day",
        "since": start.isoformat(),
        "series": [
            {**counts, "time": (start + timedelta(days=i)).isoformat()}
            for i in range(0, (today - start).days + 1, step)
        ],
    }


@pytest.mark.parametrize(("days", "weekly"), [(40, False), (800, True)])
async def test_all_history_preserves_full_totals_and_source_buckets(desktop, days, weekly):
    http, serve, requests, _ = desktop
    totals = {"calls": 3, "errors": 1, "input": 7001, "output": 23, "cost": 0.00516, "unpriced": 1}
    fixture = all_usage(days, weekly=weekly) | totals
    fixture["series"][0].update(totals)
    # A source-local offset change across the history keeps its calendar alignment.
    offset_start = fixture["since"].replace("+00:00", "+01:00")
    fixture["since"] = fixture["series"][0]["time"] = offset_start
    fixture["series"][1]["cost"] = None
    serve(fixture)
    result = await http.get("overview?period=all")
    assert result.status_code == 200
    view = result.json()
    assert view["period"] == "all" and view["state"] == "available"
    assert view["since"] == offset_start and view["bucket"] == fixture["bucket"]
    assert view["metrics"] == {"calls": 3, "errors": 1, "input_tokens": 7001, "output_tokens": 23}
    assert view["pricing"] == {"currency": "USD", "cost_usd": 0.00516, "unpriced_calls": 1}
    assert len(view["series"]) == len(fixture["series"])
    assert view["series"][0]["cost_usd"] == 0.00516 and view["series"][0]["unpriced_calls"] == 1
    assert view["series"][1]["cost_usd"] is None
    assert requests[0].startswith("GET /v1/magpie/usage?period=all HTTP/1.1\r\n")


async def test_all_history_empty_ledger_has_an_explicit_zero_bucket(desktop):
    http, serve, _, _ = desktop
    fixture = all_usage()
    serve(fixture)
    view = (await http.get("overview?period=all")).json()
    assert view["state"] == "available" and view["bucket"] == "day"
    assert view["metrics"] == {"calls": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0}
    assert view["pricing"] == {"currency": "USD", "cost_usd": 0, "unpriced_calls": 0}
    assert view["series"] == [
        {
            "time": fixture["since"],
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0,
            "unpriced_calls": 0,
        }
    ]
    assert view["models"] == []


async def test_invalid_all_history_window_is_unavailable(desktop):
    http, serve, _, _ = desktop
    fixture = all_usage(40)
    tomorrow = (datetime.fromisoformat(all_usage()["since"]) + timedelta(days=1)).isoformat()
    for change in (
        {"period": "30d"},
        {"bucket": "hour"},
        {"bucket": "week", "since": "2020-01-01T00:00:00+00:00"},
        {"since": tomorrow},
        {"since": fixture["since"].replace("T00:", "T01:")},
        {"since": fixture["since"].replace("+00:00", "+00:60")},
    ):
        serve(fixture | change)
        result = await http.get("overview?period=all")
        assert result.status_code == 200
        view = result.json()
        assert view["state"] == "unavailable" and view["scope"] == "dedicated"
        assert view["series"] == view["models"] == [] and view["metrics"]["calls"] is None


async def test_all_history_gaps_and_bad_points_keep_independent_totals(desktop):
    http, serve, _, _ = desktop
    fixture = all_usage(40) | {"calls": 3, "cost": 0.00516}
    rows = fixture["series"]
    same_day = rows[0] | {"time": rows[0]["time"].replace("+00:00", "+01:00")}
    non_midnight = rows[1] | {"time": rows[1]["time"].replace("T00:", "T01:")}
    future = rows[-1] | {
        "time": (datetime.fromisoformat(rows[-1]["time"]) + timedelta(days=1)).isoformat()
    }
    for series, count in (
        ([], 0),
        (rows[1:], 40),
        (rows[:1] + rows[2:], 40),
        (rows + [same_day], 0),
        (rows + [future], 0),
        (rows[:1] + [non_midnight], 0),
    ):
        serve(fixture | {"series": series})
        view = (await http.get("overview?period=all")).json()
        assert view["state"] == "partial" and len(view["series"]) == count
        assert view["metrics"]["calls"] == 3 and view["pricing"]["cost_usd"] == 0.00516


async def test_all_history_has_a_bounded_larger_upstream_payload(desktop):
    http, serve, _, _ = desktop
    fixture = all_usage() | {"sessions": [{"id": "private", "details": "x" * 300_000}]}
    serve(fixture)
    result = await http.get("overview?period=all")
    assert result.json()["state"] == "available" and "private" not in result.text
    fixture["sessions"][0]["details"] = "x" * (2 * 1024 * 1024)
    serve(fixture)
    view = (await http.get("overview?period=all")).json()
    assert view["state"] == "unavailable" and view["reason"] == "invalid_response"


async def test_model_breakdown_uses_only_static_allowlisted_pairs(desktop, monitor):
    http, serve, requests, origin = desktop
    _, configure, providers = monitor
    config = json.loads(providers.read_text())
    config["providers"].append({"id": "second", "models": ["a", "b", "duplicate"], "listOff": True})
    providers.write_text(json.dumps(config))
    allowlist = '{"fixture":["a","unmapped"],"second":["a","b","duplicate"]}'
    configure(magpie_monitor_origin=origin, magpie_monitor_public_models=allowlist)
    row = {
        "provider": "fixture",
        "model": "a",
        "calls": 1,
        "input": 5,
        "output": 2,
        "cost": 0.125,
        "unpriced": 0,
        "id": "private group",
        "name": "private display",
    }
    serve(
        all_usage()
        | {
            "models": [
                row,
                row | {"host": "private-host", "calls": 2, "input": 7, "cost": 0.25},
                row | {"provider": "second", "output": None, "unpriced": 1},
                row | {"provider": "second", "model": "b", "calls": False, "cost": -1},
                row | {"provider": "second", "model": "duplicate"},
                row | {"provider": "second", "model": "duplicate", "calls": 100},
                row | {"model": "private-model", "calls": 100},
                row | {"model": "unmapped", "calls": 100},
                row | {"provider": "private-provider", "calls": 100},
                row | {"provider": ["fixture"], "calls": 100},
            ]
        }
    )
    result = await http.get("overview?period=all")
    assert result.status_code == 200
    view = result.json()
    assert view["state"] == "available"
    assert view["models"] == [
        {
            "id": "a",
            "calls": 4,
            "input_tokens": 17,
            "output_tokens": None,
            "cost_usd": 0.5,
            "unpriced_calls": 1,
        },
        {
            "id": "b",
            "calls": None,
            "input_tokens": 5,
            "output_tokens": 2,
            "cost_usd": None,
            "unpriced_calls": 0,
        },
    ]
    assert "private" not in result.text and "provider" not in result.text
    providers.chmod(0o644)
    assert (await http.get("overview?period=all")).json()["models"] == []
    configure(magpie_monitor_origin=origin, magpie_monitor_enterprise_id="other")
    before = len(requests)
    view = (await http.get("overview?period=all")).json()
    assert view["scope"] == "unverified" and view["models"] == [] and len(requests) == before


async def test_invalid_input_and_window(desktop):
    http, serve, requests, _ = desktop
    for params in ({"period": "90d"}, {"url": "http://other.invalid"}):
        assert (await http.get("overview", params=params)).status_code == 422
    assert not requests
    for fixture in (
        desktop_usage("today"),
        desktop_usage("7d", days_old=1),
        desktop_usage("7d") | {"since": "private"},
        {"period": "7d", "calls": 0},
    ):
        serve(fixture)
        view = (await http.get("overview")).json()
        assert view["state"] == "unavailable" and not view["series"]
        assert view["metrics"]["calls"] is None and view["read_at"] is None


async def test_missing_fields_and_gapped_series_are_not_complete_zero(desktop):
    http, serve, _, _ = desktop
    fixture = desktop_usage("7d")
    del fixture["errors"]
    fixture["series"][0]["input"] = True
    fixture["series"].pop(1)
    fixture["output"] = -1
    serve(fixture)
    view = (await http.get("overview")).json()
    assert view["state"] == "partial" and view["reason"] and view["read_at"]
    assert view["metrics"] == {
        "calls": 3,
        "errors": None,
        "input_tokens": 7001,
        "output_tokens": None,
    }
    assert len(view["series"]) == 6 and view["series"][0]["input_tokens"] is None


async def test_upstream_failures_do_not_follow_redirect_or_invent_usage(desktop):
    http, serve, requests, origin = desktop
    for body, status, headers, stall in [
        (b"private", "403 Forbidden", "", False),
        (b"private", "302 Found", f"Location: {origin}/private\r\n", False),
        (b"{", "200 OK", "", False),
        (b"x" * 300000, "200 OK", "", False),
        (b"x", "200 OK", "", True),
    ]:
        before = len(requests)
        serve(body, status, headers, stall)
        result = await http.get("overview")
        view = result.json()
        assert result.status_code == 200 and view["state"] == "unavailable"
        assert view["scope"] == "dedicated" and view["reason"] and view["read_at"] is None
        assert not view["series"] and all(v is None for v in view["metrics"].values())
        assert view["pricing"] == {"currency": "USD", "cost_usd": None, "unpriced_calls": None}
        assert "private" not in result.text and len(requests) == before + 1
