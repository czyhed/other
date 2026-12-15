"""Synthetic employee calls through Redis, the real projector, PG and admin readback."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from ajazz_workbench import gateway_calls
from ajazz_workbench.contracts.usage import ScheduledUsagePrice
from ajazz_workbench.services.usage_events import _usage_keys
from ajazz_workbench.usage_projection import project_batch
from test_admin_models import admin_models as admin_models  # noqa: PLC0414 -- pytest fixture
from test_admin_mvp_integration import projection_sessions as projection_sessions  # noqa: PLC0414
from test_admin_usage import get_json
from test_first_login_model_group import infer
from test_model_access_runtime import MODEL_SESSION, A, B
from test_usage_capture import TOKENS


@pytest.fixture
async def priced_calls(admin_models, projection_sessions, magpie, monkeypatch):
    admin, _, config, desktop, headers, _, redis, _, employee, _ = admin_models
    base = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
    config.usage_price_schedule = tuple(
        ScheduledUsagePrice.model_validate(
            {
                "model_id": A,
                "version": version,
                "effective_at": base + timedelta(seconds=offset),
                "input_usd_per_million": rate,
                "output_usd_per_million": "3",
            }
        )
        for version, offset, rate in [("fixture-next", 2, "5"), ("fixture-first", 0, "1")]
    )
    ticket = (await desktop.post(MODEL_SESSION, headers=headers)).json()
    magpie[3]["usage"] = TOKENS
    for offset in (-1, 0, 1, 2):
        stamp = base + timedelta(seconds=offset)

        class Clock:
            @staticmethod
            def now(zone, instant=stamp):
                return instant

        monkeypatch.setattr(gateway_calls, "datetime", Clock)
        result = await infer(desktop, ticket, A)
        assert result.status_code == 200, result.text

    # Configuration can rotate before projection. Replay an actual serialized receipt.
    config.usage_price_schedule = ()
    stream, _ = _usage_keys(config.admin_enterprise_id)
    payloads = await redis.xrange(stream)
    assert len(payloads) == 8
    assert (
        await project_batch(
            redis, projection_sessions, config.admin_enterprise_id, consumer="prices"
        )
        == 8
    )
    await redis.xadd(stream, payloads[-1][1])
    assert (
        await project_batch(
            redis, projection_sessions, config.admin_enterprise_id, consumer="prices"
        )
        == 1
    )
    return admin, config, base, employee


async def test_call_time_rates_and_unpriced_tokens_survive_replay(priced_calls):
    admin, _, base, employee = priced_calls
    params = {
        "from": (base - timedelta(seconds=2)).isoformat(),
        "model_id": A,
        "employee_id": employee,
    }
    rows = (await get_json(admin, "calls", params))["items"]
    assert [
        (
            r["total_tokens"],
            r["price_version"],
            r["cost_usd"],
            r.get("input_usd_per_million"),
            r.get("output_usd_per_million"),
        )
        for r in reversed(rows)
    ] == [
        (8, None, None, None, None),
        (8, "fixture-first", "0.00001400000000", "1.00000000", "3.00000000"),
        (8, "fixture-first", "0.00001400000000", "1.00000000", "3.00000000"),
        (8, "fixture-next", "0.00003400000000", "5.00000000", "3.00000000"),
    ]
    (row,) = (await get_json(admin, "usage", params | {"group_by": "employee"}))["items"]
    assert (
        row["dispatched_calls"],
        row["confirmed_tokens"],
        row["unpriced_calls"],
        row["cost_usd"],
    ) == (4, 32, 1, "0.00006200000000")


async def test_verified_model_comparison_is_independent_of_employee_totals(
    priced_calls, tmp_path, monkeypatch, record_property
):
    admin, config, base, _ = priced_calls
    config.magpie_monitor_enterprise_id = config.admin_enterprise_id
    config.magpie_monitor_origin = "http://127.0.0.1:21083"
    provider = tmp_path / "providers.json"
    provider.write_text(
        json.dumps(
            {
                "providers": [{"id": "fixture", "models": [A, B], "listOff": True}],
                "noAutoGroups": True,
            }
        )
    )
    provider.chmod(0o600)
    config.magpie_monitor_providers_file = provider
    config.magpie_monitor_public_models = json.dumps({"fixture": [A, B]})
    since = (base - timedelta(days=5)).replace(hour=0)
    until = base + timedelta(seconds=2)  # excludes the fourth call at this instant
    model = {
        "provider": "fixture",
        "model": A,
        "calls": 4,
        "input": 19,
        "output": 12,
        "unpriced": 2,
        "cost": 0.125,
    }
    source = {
        "period": "7d",
        "since": since.isoformat(),
        "until_exclusive": until.isoformat(),
        "bucket": "day",
        "calls": 999,
        "models": [model, model | {"model": B, "calls": 995}],
    }

    async def stub(self, request):
        assert str(request.url) == "http://127.0.0.1:21083/v1/magpie/usage?period=7d"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            stream=httpx.ByteStream(json.dumps(source).encode()),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", stub)
    path = "usage/reconciliation"
    query = {"model_id": A}
    report = await get_json(admin, path, query)
    assert report["reason"] is None and report["window"] is not None
    assert report["window"]["to"] == until.isoformat().replace("+00:00", "Z")
    assert report["window"]["from"] == since.isoformat().replace("+00:00", "Z")
    assert report["ledger"] == {
        "calls": 3,
        "tokens": 24,
        "unpriced": 1,
        "cost_usd": "0.00002800000000",
    }
    assert report["magpie"] == {"calls": 4, "tokens": 31, "unpriced": 2, "cost_usd": "0.125"}
    assert report["difference"] == {"calls": 1, "tokens": 7, "unpriced": 1}
    record_property("same_scope", json.dumps(report))
    assert (await admin.get(path, params=query | {"employee_id": "forged"})).status_code == 422

    async def unavailable(reason, params=query):
        response = await get_json(admin, path, params)
        assert response["reason"] == reason and response["difference"] is None
        assert response["magpie"] is None and response["ledger"] is None

    await unavailable("model_unverified", {"model_id": "fixture/absent"})
    source["models"].append(model | {"provider": "other"})
    await unavailable("window_unverified")
    source["models"].pop()
    source["models"].pop()  # truncated model breakdown cannot certify completeness
    await unavailable("window_unverified")
    source["calls"] = 4
    model["unpriced"] = None
    partial = await get_json(admin, path, query)
    assert partial["magpie"]["unpriced"] is None and partial["difference"]["unpriced"] is None
    source.pop("until_exclusive")  # client read_at is not a verified source cutoff
    await unavailable("window_unverified")
    config.magpie_monitor_enterprise_id = "other-fixture"
    await unavailable("scope_unverified")
    admin.cookies.clear()
    assert (await admin.get(path, params=query)).status_code == 401
