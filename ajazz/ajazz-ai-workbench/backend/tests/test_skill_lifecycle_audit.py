"""Company Skill business outcomes as queried by the enterprise superadmin."""

import base64

import pytest
from test_admin import client
from test_admin import deployment as deployment  # noqa: PLC0414 -- fixture
from test_admin_accounts import open_superadmin
from test_company_skill_routes import publish_reviewed, submit_and_review
from test_company_skill_routes import signing_key as signing_key  # noqa: PLC0414 -- fixture
from test_company_skills import package
from test_platform_audit import project


@pytest.fixture
async def publisher(deployment, signing_key, monkeypatch):
    cfg, _, _ = deployment
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    async with client() as admin:
        headers = await open_superadmin(admin)
        member = await admin.post(
            "employees", headers=headers, json={"stable_user_id": "skill-member", "name": "Member"}
        )
        assert member.status_code == 201
        body = {
            "version": "1.0.0",
            "department_ids": [member.json()["department_id"]],
            "package_base64": base64.b64encode(package()).decode(),
        }
        yield cfg, admin, headers, body


async def outcomes(cfg, admin, response):
    project(cfg.admin_enterprise_id)
    page = await admin.get("audit", params={"page_size": 100})
    assert page.status_code == 200
    return [
        row for row in page.json()["items"] if row["request_id"] == response.headers["x-request-id"]
    ]


async def test_committed_publication_and_withdrawal_are_skill_operations(publisher):
    cfg, admin, headers, body = publisher
    path, submitted, content, security = await submit_and_review(admin, headers, body)
    sid = submitted.json()["id"]
    release = await admin.post(
        path + "/publish", headers=headers, json={"department_ids": body["department_ids"]}
    )
    assert release.status_code == 200
    resource = release.json()["release_id"]
    withdrawn = await admin.post(f"skills/{resource}/withdraw", headers=headers)
    assert withdrawn.status_code == 200
    for response, action, target in (
        (content, "review_skill_content", sid),
        (security, "review_skill_security", sid),
        (release, "publish_skill", resource),
        (withdrawn, "withdraw_skill", resource),
    ):
        records = [row for row in await outcomes(cfg, admin, response) if row["action"] == action]
        assert [(row["category"], row["result"]) for row in records] == [
            ("skill", "success"),
            ("skill", "attempt"),
        ]
        assert records[0]["resource_id"] == target
        assert all(row["actor_role"] == "superadmin" for row in records)


async def test_submission_has_distinct_upload_and_archive_scan_outcomes(publisher):
    cfg, admin, headers, body = publisher
    submitted = await admin.post("skills", headers=headers, json=body)
    assert submitted.status_code == 201
    rows = await outcomes(cfg, admin, submitted)
    assert [(r["action"], r["result"]) for r in reversed(rows)] == [
        ("upload_skill", "attempt"),
        ("scan_skill", "success"),
        ("upload_skill", "success"),
    ]
    assert {r["resource_id"] for r in rows if r["result"] == "success"} == {submitted.json()["id"]}
    assert len({r["detail_json"]["operation_id"] for r in rows}) == 1
    for r in rows:
        assert (r["category"], r["resource_type"], r["actor_role"]) == (
            "skill",
            "company_skill",
            "superadmin",
        )
        assert set(r["detail_json"]) == {"operation_id", "actor_source", "enterprise_id"}
    assert all(
        private not in str(rows)
        for private in (
            submitted.json()["skill_name"],
            submitted.json()["description"],
            body["package_base64"],
        )
    )


@pytest.mark.parametrize(
    ("content", "steps"),
    [
        ("!invalid!", []),
        (base64.b64encode(b"private non-archive").decode(), [("scan_skill", "failure")]),
    ],
)
async def test_invalid_packages_record_only_reached_steps(publisher, content, steps):
    cfg, admin, headers, body = publisher
    refused = await admin.post("skills", headers=headers, json=body | {"package_base64": content})
    assert refused.status_code == 422
    rows = await outcomes(cfg, admin, refused)
    assert [(r["action"], r["result"]) for r in reversed(rows)] == [
        ("upload_skill", "attempt"),
        *steps,
        ("upload_skill", "failure"),
    ]
    assert (await admin.get("skills/submissions")).json()["items"] == []
    assert content not in str(rows)


async def test_download_records_verified_employee_and_never_marks_denial_as_login(
    publisher, monkeypatch, caplog
):
    import os

    from ajazz_workbench.api.routes import workbench_auth
    from ajazz_workbench.audit import stream
    from ajazz_workbench.dingtalk import VerifiedEmployee
    from ajazz_workbench.main import api
    from redis.asyncio import Redis
    from test_auth_local_services import browser, scan

    cfg, admin, headers, body = publisher

    class Directory:
        def authorization_url(self, state):
            return "https://provider.invalid/?state=" + state

        async def employee_identity(self, code):
            return VerifiedEmployee(cfg.dingtalk_corp_id, "skill-member", "Member")

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, Directory)
    async with browser() as employee:
        entered = await employee.post("auth/exchange", json=await scan(employee))
        assert entered.status_code == 200
        employee.headers["Authorization"] = "Bearer " + entered.json()["access_token"]
        payload = {k: body[k] for k in ("package_base64", "version")}
        caplog.set_level("INFO", logger="uvicorn.error")
        key = stream(cfg.dingtalk_corp_id)
        async with Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as cache:
            await cache.rename(key, key + ":saved")
            await cache.set(key, "unavailable")
            try:
                blocked = await employee.post("skills/submissions", json=payload)
                assert blocked.status_code == 503
                assert (await employee.get("skills/submissions")).json() == {"items": []}
            finally:
                await cache.rename(key + ":saved", key)
        submitted = await employee.post("skills/submissions", json=payload)
        assert submitted.status_code == 201
        sid = submitted.json()["id"]
        admin_path = "skills/submissions/" + sid
        for step, fields in (
            ("content-review", {"passed": True}),
            ("security-review", {"passed": True}),
            ("reject", {"reason": "denied"}),
            ("publish", {"department_ids": body["department_ids"]}),
        ):
            unauthorized = await employee.post(
                "https://admin.invalid/api/admin/" + admin_path + "/" + step, json=fields
            )
            assert unauthorized.status_code == 401
        assert (
            await employee.get("https://admin.invalid/api/admin/" + admin_path + "/package")
        ).status_code == 401
        negative = await admin.post(
            admin_path + "/security-review", headers=headers, json={"passed": False}
        )
        denied_publish = await admin.post(
            admin_path + "/publish",
            headers=headers,
            json={"department_ids": body["department_ids"]},
        )
        assert negative.json()["security_passed"] is False and denied_publish.status_code == 409
        reason = "private revision explanation"
        rejection = await admin.post(
            admin_path + "/reject", headers=headers, json={"reason": reason}
        )
        assert rejection.status_code == 200
        assert (await employee.get("skills/submissions")).json()["items"][0][
            "rejection_reason"
        ] == reason
        for response, action, result, role in (
            (submitted, "upload_skill", "success", "employee"),
            (negative, "review_skill_security", "failure", "superadmin"),
            (denied_publish, "publish_skill", "failure", "superadmin"),
            (rejection, "reject_skill", "success", "superadmin"),
        ):
            rows = await outcomes(cfg, admin, response)
            assert reason not in str(rows)
            assert any(
                (r["action"], r["result"], r["resource_id"], r["actor_role"])
                == (action, result, sid, role)
                for r in rows
            )
        resubmitted = await employee.post("skills/submissions", json=payload)
        assert resubmitted.status_code == 201
        assert resubmitted.json()["content_passed"] is resubmitted.json()["security_passed"] is None
        review = "skills/submissions/" + resubmitted.json()["id"]
        for step in ("content-review", "security-review"):
            assert (
                await admin.post(review + "/" + step, headers=headers, json={"passed": True})
            ).status_code == 200
        released = await admin.post(
            review + "/publish", headers=headers, json={"department_ids": body["department_ids"]}
        )
        assert released.status_code == 200
        resource = released.json()["release_id"]
        path = f"skills/{resource}/download"
        downloaded = await employee.get(path)
        assert downloaded.status_code == 200
        assert downloaded.content == base64.b64decode(body["package_base64"])
        withdrawn = await admin.post(f"skills/{resource}/withdraw", headers=headers)
        assert withdrawn.status_code == 200
        refused = await employee.get(path)
        assert refused.status_code == 404
        assert (await employee.get("https://admin.invalid/api/admin/audit")).status_code == 401
        assert all(
            private not in caplog.text
            for private in (
                reason,
                payload["package_base64"],
                submitted.json()["description"],
                entered.json()["access_token"],
                headers["X-CSRF-Token"],
            )
        )
    for response, result in ((downloaded, "success"), (refused, "failure")):
        rows = await outcomes(cfg, admin, response)
        assert [
            (
                r["category"],
                r["action"],
                r["result"],
                r["actor_id"],
                r["actor_role"],
                r["detail_json"],
            )
            for r in rows
        ] == [
            (
                "skill",
                "download_skill",
                result,
                "skill-member",
                "employee",
                {"actor_source": "dingtalk", "enterprise_id": cfg.dingtalk_corp_id},
            )
        ]
        assert rows[0]["resource_id"] == (resource if result == "success" else None)


async def test_staging_outage_pauses_publication_and_withdrawal(publisher):
    import os

    from ajazz_workbench.audit import stream
    from redis.asyncio import Redis

    cfg, admin, headers, body = publisher
    first = await publish_reviewed(admin, headers, body)
    resource = first.json()["release_id"]
    pending, *_ = await submit_and_review(admin, headers, body | {"version": "2"})
    key = stream(cfg.admin_enterprise_id)
    async with Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as cache:
        await cache.rename(key, key + ":saved")
        await cache.set(key, "unavailable")
        try:
            refused = await admin.post(
                pending + "/publish",
                headers=headers,
                json={"department_ids": body["department_ids"]},
            )
            for step, fields in (
                ("content-review", {"passed": False}),
                ("security-review", {"passed": False}),
                ("reject", {"reason": "should not persist"}),
            ):
                assert (
                    await admin.post(pending + "/" + step, headers=headers, json=fields)
                ).status_code == 503
            withdrawn = await admin.post(f"skills/{resource}/withdraw", headers=headers)
            assert (refused.status_code, withdrawn.status_code) == (503, 503)
        finally:
            await cache.rename(key + ":saved", key)
    assert [(r["id"], r["status"]) for r in (await admin.get("skills")).json()["items"]] == [
        (resource, "published")
    ]
    assert (await admin.get(pending + "/package")).status_code == 200
    assert await outcomes(cfg, admin, refused) == []
    assert await outcomes(cfg, admin, withdrawn) == []


async def test_replayed_package_receipts_do_not_duplicate_the_real_operation(publisher, deployment):
    import json
    import os

    from ajazz_workbench.audit import stream
    from redis.asyncio import Redis

    cfg, admin, headers, body = publisher
    published = await publish_reviewed(admin, headers, body)
    key = stream(cfg.admin_enterprise_id)
    async with Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True) as cache:
        deliveries = []
        for _, fields in await cache.xrange(key):
            record = json.loads(fields["event"])
            if record["request_id"] == published.headers["x-request-id"]:
                deliveries.append(fields)
        # Collect the real success receipt before the worker removes its committed outbox row.
        from ajazz_workbench.models.audit import AuditOutbox
        from sqlalchemy import select

        async with deployment[2]() as db:
            payloads = await db.scalars(
                select(AuditOutbox.payload).where(
                    AuditOutbox.enterprise_id == cfg.admin_enterprise_id
                )
            )
            deliveries.extend(
                {"event": payload}
                for payload in payloads
                if json.loads(payload)["request_id"] == published.headers["x-request-id"]
            )
        assert [
            (json.loads(d["event"])["action"], json.loads(d["event"])["result"]) for d in deliveries
        ] == [("publish_skill", "attempt"), ("publish_skill", "success")]
        original = await outcomes(cfg, admin, published)
        for delivery in deliveries:
            await cache.xadd(key, delivery)
        assert await outcomes(cfg, admin, published) == original
        assert await cache.xlen(key + ":dead") == 0
    duplicate, *_ = await submit_and_review(admin, headers, body)
    conflict = await admin.post(
        duplicate + "/publish", headers=headers, json={"department_ids": body["department_ids"]}
    )
    assert conflict.status_code == 409
    assert [(r["action"], r["result"]) for r in reversed(await outcomes(cfg, admin, conflict))] == [
        ("publish_skill", "attempt"),
        ("publish_skill", "failure"),
    ]


async def test_skill_writer_and_foreign_superadmin_cannot_read_tenant_audit(
    publisher, deployment, monkeypatch
):
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.main import api
    from test_admin import login, settings
    from test_admin_accounts import INITIAL, create_account

    cfg, owner, headers, body = publisher
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    account = await create_account(owner, headers)
    async with client() as writer:
        entered = await login(writer, username=account["username"], password=INITIAL)
        assert entered.status_code == 200
        writer_headers = headers | {"X-CSRF-Token": entered.json()["csrf_token"]}
        pending = await writer.post("skills", headers=writer_headers, json=body)
        assert pending.status_code == 201
        records = await outcomes(cfg, owner, pending)
        assert len(records) == 3 and all(
            (r["actor_id"], r["actor_role"]) == (account["id"], "admin") for r in records
        )
        record = records[0]["id"]
        sid = pending.json()["id"]
        reviewed_bytes = await writer.get(f"skills/submissions/{sid}/package")
        assert reviewed_bytes.status_code == 200
        review_reads = await outcomes(cfg, owner, reviewed_bytes)
        assert [
            (r["action"], r["result"], r["actor_role"], r["actor_id"], r["resource_id"])
            for r in review_reads
        ] == [("download_skill", "success", "admin", account["id"], sid)]
        published = await publish_reviewed(writer, writer_headers, body | {"version": "2"})
        assert published.json()["status"] == "published"
        assert (await writer.get("audit")).status_code == 403
        assert (await writer.get(f"audit/{record}")).status_code == 403
    _, other, _ = deployment
    foreign_settings = settings(other)
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: foreign_settings)
    async with client() as foreign:
        foreign_headers = await open_superadmin(foreign)
        project(other)
        page = await foreign.get(
            "audit", params={"page_size": 1, "enterprise_id": cfg.admin_enterprise_id}
        )
        assert page.status_code == 200 and page.json()["total"] == 1
        assert page.json()["items"][0]["detail_json"]["enterprise_id"] == other
        assert (
            await foreign.get(f"audit/{record}", params={"enterprise_id": cfg.admin_enterprise_id})
        ).status_code == 404
        assert (await foreign.get("skills/submissions")).json()["items"] == []
        path = "skills/submissions/" + pending.json()["id"]
        denied_read = await foreign.get(path + "/package")
        assert denied_read.status_code == 404
        denied_rows = await outcomes(foreign_settings, foreign, denied_read)
        assert [
            (r["action"], r["result"], r["actor_role"], r["resource_id"]) for r in denied_rows
        ] == [("download_skill", "failure", "superadmin", None)]
        assert sid not in str(denied_rows)
        for step, data in (
            ("reject", {"reason": "private"}),
            ("content-review", {"passed": True}),
            ("security-review", {"passed": True}),
            ("publish", {"department_ids": body["department_ids"]}),
        ):
            assert (
                await foreign.post(path + "/" + step, headers=foreign_headers, json=data)
            ).status_code == 404
        refused = await foreign.post(
            f"skills/{published.json()['release_id']}/withdraw", headers=foreign_headers
        )
        assert refused.status_code == 404
        rows = await outcomes(foreign_settings, foreign, refused)
        assert [(r["action"], r["result"], r["resource_id"]) for r in reversed(rows)] == [
            ("withdraw_skill", "attempt", None),
            ("withdraw_skill", "failure", None),
        ]


async def test_failed_outbox_write_rolls_back_only_the_release_change(
    publisher, deployment, monkeypatch
):
    from ajazz_workbench.db import get_db_session
    from ajazz_workbench.main import api
    from sqlalchemy import text

    cfg, admin, headers, body = publisher
    _, _, sessions = deployment
    release = await publish_reviewed(admin, headers, body)
    resource = release.json()["release_id"]

    pending, *_ = await submit_and_review(admin, headers, body | {"version": "2"})

    async def session_with_short_timeout():
        async with sessions() as db:
            await db.execute(text("SET LOCAL lock_timeout = '100ms'"))
            yield db

    monkeypatch.setitem(api.dependency_overrides, get_db_session, session_with_short_timeout)
    async with sessions.begin() as blocker:
        await blocker.execute(text("LOCK TABLE audit_projection_outbox IN SHARE MODE"))
        blocked = await admin.post(
            pending + "/publish", headers=headers, json={"department_ids": body["department_ids"]}
        )
        withdrawal = await admin.post(f"skills/{resource}/withdraw", headers=headers)
        assert (blocked.status_code, withdrawal.status_code) == (503, 503)
    assert [(r["id"], r["status"]) for r in (await admin.get("skills")).json()["items"]] == [
        (resource, "published")
    ]
    assert [(r["action"], r["result"]) for r in reversed(await outcomes(cfg, admin, blocked))] == [
        ("publish_skill", "attempt"),
        ("publish_skill", "failure"),
    ]
    assert [
        (r["action"], r["result"]) for r in reversed(await outcomes(cfg, admin, withdrawal))
    ] == [("withdraw_skill", "attempt"), ("withdraw_skill", "failure")]


@pytest.mark.parametrize("competing", ["publish", "reject"])
async def test_concurrent_decisions_close_submission_exactly_once(publisher, competing):
    import asyncio

    cfg, admin, headers, body = publisher
    path, *_ = await submit_and_review(admin, headers, body)
    audience = {"department_ids": body["department_ids"]}
    one, two = await asyncio.gather(
        admin.post(path + "/publish", headers=headers, json=audience),
        admin.post(
            path + "/" + competing,
            headers=headers,
            json=audience if competing == "publish" else {"reason": "Revision required"},
        ),
    )
    assert sorted([one.status_code, two.status_code]) == [200, 409]
    winner = one if one.status_code == 200 else two
    released = (await admin.get("skills")).json()["items"]
    assert len(released) == int(winner.json()["status"] == "published")
    assert (await admin.get(path + "/package")).status_code == 404
    assert (
        await admin.post(path + "/security-review", headers=headers, json={"passed": False})
    ).status_code == 409
    loser = two if one.status_code == 200 else one
    assert {r["result"] for r in await outcomes(cfg, admin, loser)} == {"attempt", "failure"}
