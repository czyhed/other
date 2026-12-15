"""Required names bind to exact upstream IDs without rewriting legacy policy."""

import json
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest
from ajazz_admin.services.model_access import AdminModelAccess
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.main import api
from test_admin_models import admin_models, writable_models

__all__ = ["admin_models", "writable_models"]
from ajazz_workbench.contracts.model_policy import AuthorizedModel

NAMES = (
    "claude-sonnet-5", "claude-sonnet-5-5", "deepseek-v4.1-flash", "glm-5.3-flash",
    "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6-astra",
    "gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "MiniMax-M4", "gemini-nano-banana-3",
)


def model(model_id):
    return AuthorizedModel(
        id=model_id, display_name=model_id,
        capabilities={"text": True, "image": False, "streaming": True},
    )


def service(ids, **settings):
    access = AdminModelAccess(None, None, Settings(_env_file=None, **settings), "fixture")
    access._policy = AsyncMock(return_value=(tuple(map(model, ids)), None, "fixture-digest"))
    return access


async def test_twelve_required_models_keep_exact_ids_and_legacy_catalog():
    ids = ["fixture/legacy-chat", *("fixture/" + name for name in reversed(NAMES))]
    result = await service(ids).catalog()
    assert [entry.name for entry in result.required_models] == list(NAMES)
    assert [entry.model_id for entry in result.required_models] == ["fixture/" + n for n in NAMES]
    assert {entry.status for entry in result.required_models} == {"available"}
    assert [entry.id for entry in result.items] == ids
    assert result.writes_enabled is False


@pytest.mark.parametrize("replacement", [None, "deepseek-4.1-flash", "DeepSeek-v4.1-flash"])
async def test_missing_or_lookalike_deepseek_is_not_silently_approved(replacement):
    ids = ["fixture/" + n for n in NAMES if n != "deepseek-v4.1-flash"]
    if replacement:
        ids.append("fixture/" + replacement)
    result = await service(ids).catalog()
    assert len(result.required_models) == 12
    assert result.required_models[2].model_dump() == {
        "name": "deepseek-v4.1-flash", "model_id": None, "status": "missing",
    }


async def test_multiple_providers_are_ambiguous_until_exact_id_is_configured():
    ids = ["fixture/" + n for n in NAMES] + ["second/deepseek-v4.1-flash"]
    result = await service(ids).catalog()
    assert result.required_models[2].status == "ambiguous"
    assert result.required_models[2].model_id is None
    configured = await service(ids, admin_required_models=("second/deepseek-v4.1-flash",)).catalog()
    assert [entry.name for entry in configured.required_models] == list(NAMES)
    assert configured.required_models[2].model_dump() == {
        "name": "deepseek-v4.1-flash", "model_id": "second/deepseek-v4.1-flash", "status": "available",
    }


@pytest.mark.parametrize("exact_present", [False, True])
async def test_required_name_does_not_match_the_tail_of_a_namespaced_model(exact_present):
    ids = ["fixture/team/claude-sonnet-5", "/claude-sonnet-5"]
    if exact_present:
        ids.append("fixture/claude-sonnet-5")
    result = await service(ids).catalog()
    assert result.required_models[0].model_dump() == {
        "name": "claude-sonnet-5",
        "model_id": "fixture/claude-sonnet-5" if exact_present else None,
        "status": "available" if exact_present else "missing",
    }


@pytest.mark.parametrize("size", [256, 257])
async def test_required_choice_obeys_default_group_write_id_length(size):
    model_id = "p" * (size - len("/claude-sonnet-5")) + "/claude-sonnet-5"
    result = await service([model_id]).catalog()
    assert result.required_models[0].model_id == (model_id if size == 256 else None)


async def test_empty_gateway_retains_all_twelve_unavailable_requirements():
    result = await service([]).catalog()
    assert len(result.required_models) == 12
    assert all(entry.status == "missing" and entry.model_id is None for entry in result.required_models)
    assert result.items == ()


async def test_explicit_generic_deployment_can_keep_its_existing_catalog():
    result = await service(["fixture/employee-chat"], admin_required_models=()).catalog()
    assert result.required_models is None
    assert result.items[0].id == "fixture/employee-chat"


@pytest.mark.parametrize("names", [
    ("",), (" x",), ("x", "x"), ("a/x", "b/x"), ("gp -6.2-sol",),
    ("fixture/legacy-chat",), ("fixture/team/claude-sonnet-5",),
    ("a/claude-sonnet-5", "b/claude-sonnet-5"),
])
def test_invalid_required_model_configuration_is_rejected(names):
    with pytest.raises(ValueError):
        Settings(_env_file=None, admin_required_models=names)


def require_models(monkeypatch, config, names=None):
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: config.model_copy(update={
        "admin_model_access_writes_enabled": True, "admin_required_models": names,
    }))


async def test_required_first_login_subset_persists_without_rewriting_employee(
    writable_models, magpie, monkeypatch,
):
    admin, headers, config, _, _, _, ledger, prefix, employee, _ = writable_models
    before = (await admin.get(f"employees/{employee}/model-access")).json()
    default = (await admin.get("model-groups/first-login-default")).json()
    magpie[1].extend({"id": "fixture/" + name} for name in NAMES)
    require_models(monkeypatch, config)
    catalog = await admin.get("models")
    assert catalog.status_code == 200
    assert len(catalog.json()["required_models"]) == 12
    assert len(catalog.json()["items"]) == 14
    assert (await admin.get("model-groups/first-login-default")).json() == default
    assert await ledger.xlen(prefix + ":model-access:audit") == 0
    selected = ["fixture/claude-sonnet-5", "fixture/gpt-image-2.6-sunburst"]
    response = await admin.put("model-groups/first-login-default", headers=headers, json={
        "expected_revision": default["revision"], "model_ids": selected,
    })
    assert response.status_code == 200, response.text
    assert response.json()["model_ids"] == selected
    assert response.json()["model_group_id"]
    assert (await admin.get("model-groups/first-login-default")).json() == response.json()
    after = (await admin.get(f"employees/{employee}/model-access")).json()
    assert {k: v for k, v in after.items() if k != "revision"} == {
        k: v for k, v in before.items() if k != "revision"
    }


async def test_default_accepts_any_catalog_model_and_rejects_ids_outside_catalog(
    writable_models, monkeypatch,
):
    admin, headers, config, _, _, _, ledger, prefix, *_ = writable_models
    group = await admin.post("model-groups", headers=headers, json={
        "name": "Existing legacy group", "model_ids": ["fixture/other-chat"],
    })
    assert group.status_code == 201
    require_models(monkeypatch, config)
    before = (await admin.get("model-groups/first-login-default")).json()
    audit_count = await ledger.xlen(prefix + ":model-access:audit")
    result = await admin.put("model-groups/first-login-default", headers=headers, json={
        "expected_revision": before["revision"], "model_ids": ["fixture/not-in-catalog"],
    })
    assert result.status_code == 422, result.text
    assert result.json()["error"]["code"] == "model_not_approved"
    assert (await admin.get("model-groups/first-login-default")).json() == before
    assert await ledger.xlen(prefix + ":model-access:audit") == audit_count
    # A catalog model outside the twelve required names is a valid choice.
    revision = before["revision"]
    for change in ({"model_ids": ["fixture/other-chat"]}, {"model_group_id": group.json()["id"]}):
        saved = await admin.put("model-groups/first-login-default", headers=headers, json={
            "expected_revision": revision, **change,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["model_ids"] == ["fixture/other-chat"]
        revision = saved.json()["revision"]


async def test_required_policy_preserves_old_default_and_allows_explicit_disable(
    writable_models, monkeypatch,
):
    admin, headers, config, *_ = writable_models
    require_models(monkeypatch, config, ())
    before = (await admin.get("model-groups/first-login-default")).json()
    saved = await admin.put("model-groups/first-login-default", headers=headers, json={
        "expected_revision": before["revision"], "model_ids": ["fixture/other-chat"],
    })
    assert saved.status_code == 200
    require_models(monkeypatch, config)
    assert (await admin.get("model-groups/first-login-default")).json() == saved.json()
    removed = await admin.put("model-groups/first-login-default", headers=headers, json={
        "expected_revision": saved.json()["revision"], "model_group_id": None,
    })
    assert removed.status_code == 200
    assert removed.json()["model_group_id"] is None


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("explicit_binding", [False, True])
def test_offline_catalog_gate_requires_all_twelve_and_emits_public_mapping(
    tmp_path, missing, explicit_binding,
):
    ids = ["fixture/" + n for n in NAMES]
    if missing:
        ids.remove("fixture/deepseek-v4.1-flash")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": i} for i in ids]}))
    command = [sys.executable, "-m", "ajazz_admin.services.model_catalog", str(catalog)]
    if explicit_binding:
        bindings = tmp_path / "bindings.json"
        bindings.write_text(json.dumps(["fixture/claude-sonnet-5"]))
        command.extend(["--required", str(bindings)])
    run = subprocess.run(command, text=True, capture_output=True, check=False)
    assert run.returncode == (1 if missing else 0), run.stderr
    result = json.loads(run.stdout)
    assert result["complete"] is not missing
    assert len(result["required_models"]) == 12
    if missing:
        assert "monitor_public_models" not in result
        assert result["required_models"][2]["status"] == "missing"
    else:
        assert result["monitor_public_models"] == {"fixture": list(NAMES)}
