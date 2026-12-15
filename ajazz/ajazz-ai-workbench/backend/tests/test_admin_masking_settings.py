"""Superadmin management goes to the same native Magpie as masking observations."""

import json

import httpx
import pytest
from ajazz_workbench.config import get_settings
from ajazz_workbench.main import api
from test_admin_gateway_governance import governance as governance  # noqa: PLC0414

PATH = "gateway/masking/settings"


@pytest.fixture
async def native(governance, tmp_path, monkeypatch):
    admin, headers, _, corp, _ = governance
    cfg = api.dependency_overrides[get_settings]()
    cfg.magpie_monitor_origin = "http://127.0.0.1:20445"
    cfg.magpie_monitor_enterprise_id = corp
    cfg.magpie_web_origin = "http://127.0.0.1:20446"
    key = tmp_path / "web-key"
    key.write_text("synthetic-test-credential")
    key.chmod(0o600)
    cfg.magpie_web_key_file = key
    state = {
        "version": "0.1.5697",
        "web": True,
        "theme": "dark",
        "redact": True,
        "redactPersonal": True,
        "redactWords": ["Bluefin"],
        "redactWordsWhole": True,
        "redactRules": [{"kind": "TICKET", "prefix": "tk-"}],
        "hideRequestText": True,
        "unrelated": "private-value",
    }
    writes = []

    async def handle(self, request):
        assert request.url.host == "127.0.0.1" and request.url.port == 20446
        assert request.headers["cookie"] == "magpie_web_20446=synthetic-test-credential"
        if request.method == "POST":
            assert request.headers["origin"] == cfg.magpie_web_origin
            sent = json.loads(request.content)
            writes.append(sent)
            if request.url.path == "/api/settings/redact-rules":
                if any(r.get("regex") == "(" for r in sent["rules"]):
                    return httpx.Response(400, json={"error": "private-value"})
                if not state.get("discard"):
                    state["redactRules"] = sent["rules"]
                return httpx.Response(200, json=state)
            assert request.url.path == "/api/settings"
            # Magpie's ordinary save replaces other editable preferences, too.
            for key in ("theme", "redact", "redactPersonal", "hideRequestText"):
                state.pop(key, None)
            state.update(sent)
        else:
            assert request.url.path == "/api/settings" and request.method == "GET"
        return httpx.Response(200, json=state)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return admin, headers, state, writes, cfg


async def test_superadmin_reads_only_native_masking_configuration(native, caplog):
    admin, _, _, _, _ = native
    with caplog.at_level("INFO"):
        response = await admin.get(PATH)
    assert "action=admin_masking_settings" in caplog.text
    assert "Bluefin" not in caplog.text and "tk-" not in caplog.text
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body.pop("revision")
    assert body == {
        "enabled": True,
        "words": ["Bluefin"],
        "any_case": False,
        "whole": True,
        "rules": [{"kind": "TICKET", "prefix": "tk-"}],
    }


async def test_save_terms_preserves_preferences_and_rejects_stale_edits(native):
    admin, headers, state, writes, _ = native
    before = (await admin.get(PATH)).json()
    change = {
        "expected_revision": before["revision"],
        "words": ["蓝鲸计划"],
        "any_case": True,
        "whole": False,
    }
    assert (await admin.put(PATH, json=change)).status_code == 403
    saved = await admin.put(PATH, headers=headers, json=change)
    assert saved.status_code == 200
    assert saved.json() == (await admin.get(PATH)).json()
    assert (
        saved.json()["words"] == ["蓝鲸计划"]
        and saved.json()["any_case"]
        and not saved.json()["whole"]
    )
    assert saved.json()["rules"] == before["rules"]
    assert state["theme"] == "dark" and state["redactPersonal"] and state["hideRequestText"]
    assert not {"unrelated", "redactRules", "version", "web"}.intersection(writes[0])
    assert (await admin.put(PATH, headers=headers, json=change)).status_code == 409
    assert len(writes) == 1


async def test_native_prefix_and_regex_round_trip_and_invalid_pattern_is_private(native):
    admin, headers, state, writes, _ = native
    before = (await admin.get(PATH)).json()
    rules = [{"kind": "TICKET", "prefix": "order-"}, {"kind": "CODE", "regex": "FOO-[0-9]{5}"}]
    result = await admin.put(
        PATH, headers=headers, json={"expected_revision": before["revision"], "rules": rules}
    )
    assert result.status_code == 200
    assert result.json()["rules"] == rules and result.json()["words"] == ["Bluefin"]
    assert writes == [{"rules": rules}]
    change = {
        "expected_revision": result.json()["revision"],
        "rules": [{"kind": "CODE", "regex": "("}],
    }
    bad = await admin.put(PATH, headers=headers, json=change)
    assert bad.status_code == 422 and "private-value" not in bad.text
    assert (await admin.get(PATH)).json() == result.json()
    state["discard"] = True
    failed = await admin.put(PATH, headers=headers, json={**change, "rules": []})
    assert failed.status_code == 503
    state.pop("discard")
    removed = await admin.put(PATH, headers=headers, json={**change, "rules": []})
    assert removed.json()["rules"] == []


async def test_secret_toggle_is_independent_of_terms(native):
    admin, headers, _, _, _ = native
    before = (await admin.get(PATH)).json()
    result = await admin.put(
        PATH, headers=headers, json={"expected_revision": before["revision"], "enabled": False}
    )
    assert result.status_code == 200
    assert result.json()["words"] == ["Bluefin"] and not result.json()["enabled"]


@pytest.mark.parametrize("governance", ["admin"], indirect=True)
async def test_ordinary_admin_cannot_read_or_change_magpie_settings(native):
    admin, headers, _, writes, _ = native
    assert (await admin.get(PATH)).status_code == 403
    denied = await admin.put(
        PATH, headers=headers, json={"expected_revision": "a" * 64, "rules": []}
    )
    assert denied.status_code == 403 and not writes


async def test_no_unrelated_writes_and_no_cross_enterprise_access(native):
    admin, headers, _, writes, cfg = native
    revision = (await admin.get(PATH)).json()["revision"]
    for payload in [
        {"rules": [], "theme": "light"},
        {"rules": [{"kind": "A", "prefix": "abc", "regex": "x"}]},
        {"rules": [{"kind": "A", "prefix": "ab"}]},
        {"words": [" "], "any_case": True, "whole": True},
    ]:
        assert (
            await admin.put(PATH, headers=headers, json={"expected_revision": revision, **payload})
        ).status_code == 422
    cfg.magpie_monitor_enterprise_id = "different"
    assert (await admin.get(PATH)).status_code == 503
    assert (
        await admin.put(PATH, headers=headers, json={"expected_revision": revision, "rules": []})
    ).status_code == 503
    assert not writes
