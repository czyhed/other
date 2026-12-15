"""Production must use the dedicated reader; a generic Web URL never grants access."""

import asyncio
import json
import tempfile
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
import uvicorn
from ajazz_admin.adapters import magpie_masking
from ajazz_admin.adapters.magpie_admin import MonitorUnavailable
from ajazz_admin.services.gateway_overview import read_channels, read_overview
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.main import api
from test_admin_gateway_governance import governance as governance  # noqa: PLC0414
from test_admin_masking import KEY, RECORD, VALUE


async def test_verified_dedicated_binding_reports_reader_outage_without_fallback(tmp_path):
    cfg = Settings(
        _env_file=None,
        app_env="production",
        dingtalk_corp_id="corp",
        magpie_monitor_enterprise_id="corp",
        magpie_monitor_socket=tmp_path / "gone.sock",
    )
    view = await read_overview(cfg, "corp", "today")
    assert view.state == "unavailable" and view.reason == "upstream_unavailable"
    assert view.metrics.calls is None


@pytest.fixture
def socket_dir():
    # The Darwin AF_UNIX path limit is shorter than pytest's default temp path.
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield Path(folder)


@pytest.fixture
async def deployed(socket_dir, monkeypatch, request):
    tmp_path = socket_dir
    from ajazz_admin.magpie_reader import create_reader

    sock = tmp_path / "monitor.sock"
    providers = tmp_path / "providers.json"
    providers.write_text(
        json.dumps(
            {
                "providers": [
                    {
                        "id": "stub",
                        "models": ["chat-a", "hidden"],
                        "listOff": True,
                        "key": "not-for-the-api",
                    }
                ],
                "noAutoGroups": True,
            }
        )
    )
    providers.chmod(0o600)
    key = tmp_path / "web-key"
    key.write_text("synthetic-credential-for-reader")
    key.chmod(0o600)
    cfg = Settings(
        _env_file=None,
        app_env="production",
        dingtalk_corp_id="corp",
        magpie_monitor_enterprise_id="corp",
        magpie_monitor_socket=sock,
    )
    if getattr(request, "param", False):
        monkeypatch.setenv("MAGPIE_MASKING_MANAGEMENT_ENABLED", "true")
    reader = create_reader(
        enterprise="corp", providers=providers, public_models='{"stub":["chat-a"]}', web_key=key
    )
    calls = []
    handle = httpx.AsyncHTTPTransport.handle_async_request
    docs = {
        "/api/settings": {},
        "/api/usage": {
            "period": "7d",
            "bucket": "day",
            "since": (datetime.now(UTC) - timedelta(days=6)).strftime("%Y-%m-%dT00:00:00Z"),
            "calls": 0,
            "input": 0,
            "output": 0,
            "errors": 0,
            "sessions": ["excluded"],
        },
        "/api/masking/records": {"records": [RECORD], "more": False},
        "/api/masking/record": RECORD,
        "/api/masking/sent": {"body": VALUE["p"]},
        "/api/masking/values": {"values": {VALUE["p"]: "synthetic-text", "other": "excluded"}},
    }

    async def serve(self, request):
        if request.url.host != "magpie":
            return await handle(self, request)
        assert request.url.port == 3430
        assert request.headers["cookie"].split("=", 1) == ["magpie_web_3430", key.read_text()]
        assert "authorization" not in request.headers
        calls.append(request.url.path)
        if request.method == "POST" and request.url.path == "/api/settings/redact-rules":
            docs["/api/settings"]["redactRules"] = json.loads(request.content)["rules"]
            return httpx.Response(200, json=docs["/api/settings"])
        doc = docs[request.url.path]
        if isinstance(doc, int):
            return httpx.Response(doc, text="excluded")
        return httpx.Response(200, json=doc)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", serve)
    server = uvicorn.Server(
        uvicorn.Config(reader, uds=str(sock), lifespan="off", log_config=None, access_log=False)
    )
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(4):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        yield cfg, calls, docs
    finally:
        server.should_exit = True
        await task


@pytest.mark.parametrize("deployed", [False, True], indirect=True)
async def test_reader_requires_explicit_enablement_to_manage_native_settings(deployed, request):
    from ajazz_admin.adapters import masking_settings

    cfg, calls, docs = deployed
    docs["/api/settings"] = {
        "version": "0.1.6388",
        "web": True,
        "redactWords": ["test-word"],
        "private": "not-for-api",
    }
    if not request.node.callspec.params["deployed"]:
        with pytest.raises(MonitorUnavailable):
            await masking_settings.read(cfg, "corp")
        assert not calls
        return
    try:
        before = await masking_settings.read(cfg, "corp")
    except MonitorUnavailable:
        before = None
    assert before is not None and before.words == ["test-word"]
    assert "not-for-api" not in before.model_dump_json()
    change = masking_settings.Rules(
        expected_revision=before.revision,
        rules=[masking_settings.Rule(kind="PRIVATE_ID", regex="abc[0-9]{4}")],
    )
    after = await masking_settings.save(cfg, "corp", change)
    assert after.rules == change.rules and after.words == before.words
    with pytest.raises(MonitorUnavailable, match="settings_conflict"):
        await masking_settings.save(cfg, "corp", change)
    with pytest.raises(MonitorUnavailable, match="scope_unverified"):
        await masking_settings.save(cfg, "wrong", change)
    assert calls.count("/api/settings/redact-rules") == 1


async def test_production_uses_only_projected_views_from_its_own_reader(deployed):
    cfg, calls, docs = deployed
    view = await read_channels(cfg, "corp")
    assert [(row.id, row.models) for row in view.channels] == [("stub", ["chat-a"])]
    overview = await read_overview(cfg, "corp", "7d")
    assert overview.metrics.calls == 0 and "excluded" not in overview.model_dump_json()
    docs["/api/usage"] = 403
    denied = await read_overview(cfg, "corp", "7d")
    assert denied.metrics.calls is None and denied.reason == "upstream_denied"
    rows = await magpie_masking.records(cfg, "corp", {"limit": 50})
    assert rows.records[0].key == KEY and "private" not in rows.model_dump_json()
    detail = await magpie_masking.content(cfg, "corp", KEY)
    assert detail.values == {VALUE["p"]: "synthetic-text"}
    docs["/api/masking/record"] = 404
    with pytest.raises(MonitorUnavailable, match="missing_record"):
        await magpie_masking.record(cfg, "corp", KEY)
    assert calls.count("/api/masking/values") == 1


async def test_unbound_or_mismatched_reader_never_returns_global_data(deployed):
    cfg, calls, _ = deployed
    for corp, binding in [("corp", ""), ("corp", "other"), ("other", "other")]:
        scoped = cfg.model_copy(
            update={"dingtalk_corp_id": corp, "magpie_monitor_enterprise_id": binding}
        )
        assert (await read_channels(scoped, corp)).channels == []
        assert (await read_overview(scoped, corp, "7d")).metrics.calls is None
        with pytest.raises(MonitorUnavailable):
            await magpie_masking.content(scoped, corp, KEY)
    assert not calls
    async with httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds=str(cfg.magpie_monitor_socket)),
        base_url="http://reader",
    ) as client:
        for path in (
            "/docs",
            "/openapi.json",
            "/api/providers",
            "/api/masking/values",
            "/usage/clear",
        ):
            headers = {"X-Monitor-Scope": sha256(b"corp").hexdigest()}
            assert (await client.post(path, headers=headers)).status_code in (404, 405)
            assert (await client.get(path, headers=headers)).status_code == 404
        assert (await client.get("/channels")).status_code == 403
    assert not calls


@pytest.mark.parametrize("governance", ["admin"], indirect=True)
async def test_ordinary_admin_still_needs_superadmin_before_reader(
    governance, monkeypatch, tmp_path
):
    admin, _, _, corp, _ = governance
    cfg = api.dependency_overrides[get_settings]()
    cfg.magpie_monitor_enterprise_id = corp
    cfg.magpie_monitor_socket = tmp_path / "missing.sock"
    response = await admin.get("gateway/masking/content", params={"key": KEY})
    assert response.status_code == 403


async def test_overview_follows_native_currency_without_exposing_settings(deployed):
    cfg, _, docs = deployed
    docs["/api/usage"].update(cost=0.5, calls=8, errors=1, canceled=1)
    for prefs, expected in [
        ({"currency": "cny", "fx": {"rate": 7.25}}, {"rate": 7.25, "stale": False}),
        (
            {"currency": "provider", "totalCurrency": "cny", "fx": {"rate": 7, "stale": True}},
            {"rate": 7, "stale": True},
        ),
        ({"currency": "usd", "totalCurrency": "cny", "fx": {"rate": 7}}, None),
        ({"currency": "provider"}, None),
        *[
            ({"currency": "cny", "fx": {"rate": rate}}, {"rate": None, "stale": False})
            for rate in (None, -1, 0, True, "7", 2**53)
        ],
        (403, None),
    ]:
        docs["/api/settings"] = (
            {**prefs, "redactWords": ["private-term"]} if isinstance(prefs, dict) else prefs
        )
        view = await read_overview(cfg, "corp", "7d")
        assert view.model_dump()["display_cny"] == expected
        assert view.pricing.currency == "USD" and view.pricing.cost_usd == 0.5
        assert view.quality.success_percent == 75
        assert "private-term" not in view.model_dump_json()
