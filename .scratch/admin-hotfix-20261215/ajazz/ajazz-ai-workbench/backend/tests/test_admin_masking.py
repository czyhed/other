"""Public AJAZZ masking views read Magpie Web through a dedicated server session."""

import json
import secrets

import httpx
import pytest
from ajazz_workbench.config import get_settings
from ajazz_workbench.main import api
from test_admin import client
from test_admin_gateway_governance import governance as governance  # noqa: PLC0414

PATH = "gateway/masking/"
KEY = "1797161399999999999"
STAMP = "2026-12-13T09:00:00Z"
VALUE = {"p": "{{TERM_example2}}", "k": "TERM", "b": "word", "n": 3, "h": "private", "l": 8}
RECORD = {
    "t": STAMP,
    "key": KEY,
    "agent": "codex",
    "provider": "stub",
    "model": "chat-a",
    "values": [VALUE],
    "n": 3,
    "took": 9,
    "session": "private",
    "snips": {"raw": "private"},
    "back": {VALUE["p"]: 1},
}


@pytest.fixture
async def masking(governance, monkeypatch, tmp_path):
    admin, _, _, corp, _ = governance
    cfg = api.dependency_overrides[get_settings]()
    secret = secrets.token_hex(24)
    key = tmp_path / "web-key"
    key.write_text(secret)
    key.chmod(0o600)
    providers = tmp_path / "providers.json"
    providers.write_text(
        json.dumps(
            {
                "noAutoGroups": True,
                "providers": [{"id": "stub", "models": ["chat-a"], "listOff": True}],
            }
        )
    )
    providers.chmod(0o600)
    settings = cfg.model_copy(
        update={
            "magpie_monitor_origin": "http://127.0.0.1:20445",
            "magpie_monitor_enterprise_id": corp,
            "magpie_monitor_providers_file": providers,
            "magpie_monitor_public_models": '{"stub":["chat-a"]}',
            "magpie_web_origin": "http://127.0.0.1:20546",
            "magpie_web_key_file": key,
        }
    )
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: settings)
    calls = []
    documents = {
        "summary": {
            "days": [{"day": "2026-12-13", "n": 3, "requests": 1, "distinct": 1}],
            "n": 3,
            "requests": 1,
            "distinct": 1,
            "agents": [{"name": "codex", "n": 3}],
            "providers": [{"name": "stub", "n": 3}],
            "kinds": [{"name": "TERM", "n": 3}],
            "by": {"word": 1},
            "values": [
                {
                    "p": VALUE["p"],
                    "kind": "TERM",
                    "by": "word",
                    "head": "private",
                    "requests": 1,
                    "last": STAMP,
                    "n": 3,
                }
            ],
            "checked": [{"name": "codex", "looked": 4, "masked": 1}],
        },
        "records": {"records": [RECORD], "more": False},
        "record": RECORD,
    }

    async def transport(self, request):
        calls.append(request.url)
        assert request.url.host == "127.0.0.1" and request.url.port == 20546
        if request.url.path == "/api/masking/values":
            assert request.method == "POST"
            assert json.loads(request.content) == {"ps": [VALUE["p"]]}
        else:
            assert request.method == "GET"
        assert request.headers["cookie"].split("=", 1) == ["magpie_web_20546", secret]
        assert "authorization" not in request.headers
        doc = documents[request.url.path.removeprefix("/api/masking/")]
        if isinstance(doc, int):
            return httpx.Response(doc, text="private error", request=request)
        return httpx.Response(200, json=doc, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    return admin, calls, documents, settings


async def test_masking_summary_is_native_and_never_exposes_source_values(masking):
    admin, calls, _, _ = masking
    response = await admin.get(PATH + "summary?days=30")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert calls[0].query == b"days=30"
    body = response.json()
    assert body["n"] == 3 and body["checked"][0]["looked"] == 4
    assert body["restored"] is None and body["checked"][0]["whole"] == 0
    assert body["values"] == [{"kind": "TERM", "by": "word", "requests": 1, "last": STAMP, "n": 3}]
    assert "private" not in response.text and VALUE["p"] not in response.text


async def test_masking_record_filters_and_detail_preserve_only_observation_metadata(masking):
    admin, calls, _, _ = masking
    listing = await admin.get(
        PATH + "records",
        params={
            "before": "1797161400000000000",
            "limit": 50,
            "provider": "stub",
            "agent": "codex",
            "kind": "TERM",
            "by": "word",
            "q": "private",
        },
    )
    detail = await admin.get(PATH + "record", params={"key": KEY})
    assert listing.status_code == detail.status_code == 200
    assert dict(calls[0].params) == {
        "before": "1797161400000000000",
        "limit": "50",
        "provider": "stub",
        "agent": "codex",
        "kind": "TERM",
        "by": "word",
    }
    assert dict(calls[1].params) == {"key": KEY}
    row = {
        "key": KEY,
        "t": STAMP,
        "agent": "codex",
        "provider": "stub",
        "model": "chat-a",
        "values": [
            {
                "placeholder": VALUE["p"],
                "kind": "TERM",
                "by": "word",
                "n": 3,
                "back": 1,
                "warned": False,
            }
        ],
        "n": 3,
        "took": 0.009,
        "blocked": False,
    }
    assert detail.json() == row
    assert listing.json() == {"records": [row], "more": False}
    assert "private" not in listing.text + detail.text


@pytest.mark.parametrize("governance", ["admin"], indirect=True)
async def test_ordinary_admin_cannot_fetch_masking_content(masking):
    admin, calls, _, _ = masking
    assert (await admin.get(PATH + "content", params={"key": KEY})).status_code == 403
    assert not calls


async def test_superadmin_reads_only_the_selected_records_content(masking, caplog):
    admin, calls, docs, settings = masking
    caplog.set_level("INFO", logger="uvicorn.error.admin.audit")
    docs["sent"] = {"body": json.dumps({"text": VALUE["p"]}), "extra": "private"}
    docs["values"] = {"values": {VALUE["p"]: "synthetic-source", "other": "private"}}
    response = await admin.get(PATH + "content", params={"key": KEY, "p": "other"})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "key": KEY,
        "body": docs["sent"]["body"],
        "values": {VALUE["p"]: "synthetic-source"},
    }
    assert "action=admin_masking_content" in caplog.text
    assert "synthetic-source" not in caplog.text
    assert [url.path.rsplit("/", 1)[1] for url in calls] == ["record", "sent", "values"]
    assert dict(calls[1].params) == {"key": KEY}
    docs["sent"] = 404
    expired = await admin.get(PATH + "content", params={"key": KEY})
    assert expired.json() == {"key": KEY, "body": None, "values": {}}
    docs["record"] = {**RECORD, "blocked": True}
    calls.clear()
    assert (await admin.get(PATH + "content", params={"key": KEY})).json()["body"] is None
    assert len(calls) == 1
    docs["record"] = {**RECORD, "key": "1"}
    assert (await admin.get(PATH + "content", params={"key": KEY})).status_code == 503
    assert len(calls) == 2
    settings.magpie_monitor_enterprise_id = "other"
    assert (await admin.get(PATH + "content", params={"key": KEY})).status_code == 503
    assert len(calls) == 2


async def test_observation_requires_an_admin_and_a_dedicated_enterprise(masking):
    admin, calls, _, settings = masking
    async with client() as employee:
        employee.headers.update({"Authorization": "Bearer desktop-only"})
        unauthorized = await employee.get(PATH + "summary")
    assert unauthorized.status_code == 401
    assert not calls
    settings.magpie_monitor_enterprise_id = "different-enterprise"
    response = await admin.get(PATH + "summary")
    assert response.status_code == 503
    assert not calls


async def test_observation_distinguishes_empty_unavailable_and_missing(masking):
    admin, calls, docs, _ = masking
    docs["records"] = {"records": [], "more": False}
    assert (await admin.get(PATH + "records")).json() == docs["records"]
    docs["record"] = 404
    missing = await admin.get(PATH + "record", params={"key": KEY})
    assert missing.status_code == 404 and "private error" not in missing.text
    docs["summary"] = 403
    unavailable = await admin.get(PATH + "summary")
    assert unavailable.status_code == 503 and "private error" not in unavailable.text
    count = len(calls)
    assert (await admin.get(PATH + "records?before=invalid")).status_code == 422
    assert len(calls) == count
