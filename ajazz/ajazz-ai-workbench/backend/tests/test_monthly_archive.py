"""Opt-in recovery rehearsal on a disposable mount and migrated local DB template."""

import asyncio
import hashlib
import json
import os
import re
import shlex
import sys
from configparser import ConfigParser
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest


@pytest.fixture
async def archive():
    volume = os.getenv("ARCHIVE_TEST_VOLUME")
    if not volume:
        pytest.skip("requires a disposable mounted archive volume and local template_archive")
    mount = Path(volume)
    assert mount.is_mount() and os.environ["ARCHIVE_TEST_PREFIX"].startswith("ajazz-audit10-")
    dataset = uuid4()
    root = mount / str(dataset)
    root.mkdir()
    admin = await asyncpg.connect("postgresql://postgres@127.0.0.1/postgres")
    names = [f"archive_{role}_{dataset.hex}" for role in ("source", "restore")]
    connections = []
    created = []
    env = os.environ.copy()
    env.update(ARCHIVE_MOUNT=str(mount), ARCHIVE_ID=str(dataset))
    try:
        for role, name in zip(("SOURCE", "RESTORE"), names, strict=True):
            await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template_archive')
            created.append(name)
            url = f"postgresql://postgres@127.0.0.1/{name}"
            env[f"ARCHIVE_{role}_DSN"] = url
            connections.append(await asyncpg.connect(url))
        src, restored = connections
        identity = await src.fetchval(
            "SELECT system_identifier::text || '/' || oid::text "
            "FROM pg_control_system(), pg_database WHERE datname=current_database()"
        )
        (root / "source").write_text(identity + "\n")
        await admin.execute(f"COMMENT ON DATABASE {names[1]} IS 'ajazz-archive-restore:{dataset}'")
        cutoff = await src.fetchval(
            "SELECT date_trunc('month',now() AT TIME ZONE 'UTC') - interval '12 months'"
        )
        month = await src.fetchval(
            "SELECT to_char($1::timestamp - interval '1 second','YYYY-MM')", cutoff
        )

        async def run(
            *args, ok=True, extra_env=None, python_args=("-m", "ajazz_workbench.monthly_archive")
        ):
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                *python_args,
                *args,
                env=env | (extra_env or {}),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            print(*args, proc.returncode, out.decode().strip(), err.decode().strip())
            if ok:
                assert proc.returncode == 0, err
                return [json.loads(line) for line in out.splitlines()]
            assert proc.returncode != 0
            assert b"archive_failed" in err or b"unrecognized arguments" in err
            return err

        yield src, restored, root, cutoff, month, run
    finally:
        for conn in connections:
            await conn.close()
        for name in created:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await admin.close()


async def seed(src, cutoff):
    # Both sides of midnight UTC, including the same UUID in two enterprises.
    await src.execute(
        """
        INSERT INTO usage_calls(enterprise_id,call_id,employee_id,department_id,started_at,
            model_id,dispatched,status,usage_status,request_id,total_tokens)
        SELECT corp,gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),
            ($1::timestamp AT TIME ZONE 'UTC') + delta,'fixture',true,'ok','known',req::uuid,17
        FROM (VALUES ('alpha',interval '-1 microsecond','10000000-0000-4000-8000-000000000001'),
            ('beta',interval '-1 day','10000000-0000-4000-8000-000000000001'),
            ('alpha',interval '-1 day',NULL),('alpha',interval '0 seconds',NULL)) v(corp,delta,req)
    """,
        cutoff,
    )
    await src.execute(
        """
        INSERT INTO audit_log(category,action,actor_id,actor_role,resource_type,result,
            detail_json,request_id,created_at)
        SELECT 'model','call','system','system','model','ok',jsonb_build_object('enterprise_id',corp,'request_id',req),
            req,($1::timestamp AT TIME ZONE 'UTC') + delta FROM (VALUES
            ('alpha',interval '-1 second','10000000-0000-4000-8000-000000000001'),
            ('gamma',interval '-1 second','10000000-0000-4000-8000-000000000001'),
            ('alpha',interval '-1 second',NULL),('alpha',interval '0 seconds',NULL)) v(corp,delta,req)
    """,
        cutoff,
    )


async def test_cleanup_commits_independent_month_receipt(archive):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [receipt] = await run("run", "--cleanup")
    assert await src.fetchval("SELECT to_regclass('public.archive_checkpoints') IS NOT NULL")
    stored = await src.fetchrow("SELECT dataset_id, month, batch FROM public.archive_checkpoints")
    assert (str(stored["dataset_id"]), str(stored["month"]), stored["batch"]) == (
        root.name,
        month + "-01",
        receipt["batch"],
    )
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 1


@pytest.mark.parametrize("expected_number", [1, 2], ids=["different-head", "missing-tail"])
async def test_online_rows_survive_disagreement_with_independent_head(archive, expected_number):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [first] = await run("run")
    expected = f"{expected_number:08}-" + "0" * 64
    await src.execute("UPDATE public.archive_checkpoints SET batch=$1", expected)
    await run("run", "--cleanup", ok=False)
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 4
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 4
    assert await src.fetchval("SELECT batch FROM public.archive_checkpoints") == expected
    assert [path.name for path in (root / month).iterdir()] == [first["batch"]]


async def test_correct_batch_for_wrong_dataset_cannot_authorize_cleanup(archive):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [receipt] = await run("run")
    other = uuid4()
    await src.execute("UPDATE archive_checkpoints SET dataset_id=$1", other)
    failure = await run("run", "--cleanup", ok=False)
    assert json.loads(failure)["reason"] == "checkpoint_dataset"
    checkpoint = await src.fetchrow("SELECT dataset_id, batch FROM archive_checkpoints")
    assert tuple(checkpoint) == (other, receipt["batch"])
    for table in ("usage_calls", "audit_log"):
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4
    assert [path.name for path in (root / month).iterdir()] == [receipt["batch"]]


async def test_unregistered_legacy_month_needs_independent_baseline(archive):
    src, _, _, cutoff, _, run = archive
    await seed(src, cutoff)
    await run("run")
    # Schema upgrade starts with empty PostgreSQL archive metadata.
    await src.execute("TRUNCATE public.archive_checkpoints, public.archive_publications")
    await run("run", "--cleanup", ok=False)
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 4


async def test_checkpoint_write_failure_preserves_rows_and_reuses_publication(archive):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    await src.execute("""CREATE FUNCTION omit_checkpoint() RETURNS trigger LANGUAGE plpgsql
        AS $$ BEGIN RETURN NULL; END $$;
        CREATE TRIGGER omit_checkpoint BEFORE INSERT ON archive_checkpoints
        FOR EACH ROW EXECUTE FUNCTION omit_checkpoint()""")
    await run("run", "--cleanup", ok=False)
    assert await src.fetchval("SELECT count(*) FROM archive_checkpoints") == 0
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 4
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 4
    [published] = (root / month).iterdir()
    await src.execute("DROP TRIGGER omit_checkpoint ON archive_checkpoints")
    [receipt] = await run("run", "--cleanup")
    assert receipt["batch"] == published.name
    assert await src.fetchval("SELECT batch FROM archive_checkpoints") == published.name
    assert list((root / month).iterdir()) == [published]
    assert await run("run", "--cleanup") == []


async def test_daily_job_rechecks_late_months_without_removing_rows(archive):
    src, _, _, cutoff, _, run = archive
    await seed(src, cutoff)
    deploy = Path(__file__).resolve().parents[2] / "deploy/server"
    timer = ConfigParser()
    timer.read(deploy / "ajazz-monthly-archive.timer")
    assert timer.getboolean("Timer", "Persistent")
    assert re.fullmatch(
        r"\*-\*-\* (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d UTC", timer["Timer"]["OnCalendar"]
    )
    unit = ConfigParser()
    unit.read(deploy / timer["Timer"]["Unit"])
    executable, *arguments = shlex.split(unit["Service"]["ExecStart"])
    assert Path(executable).name == "python"
    first = await run(python_args=arguments)
    assert first and await run(python_args=arguments) == first
    for table in ("usage_calls", "audit_log"):
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4


async def test_corrupt_later_month_rolls_back_all_online_cleanup(archive):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    await src.execute(
        "UPDATE usage_calls SET started_at=started_at-interval '1 month' WHERE enterprise_id='beta'"
    )
    receipts = await run("run")
    assert len(receipts) == 2
    damaged = root / month / receipts[-1]["batch"] / "audit_log"
    damaged.write_bytes(damaged.read_bytes() + b"corrupt fixture")
    await run("run", "--cleanup", ok=False)
    for table in ("usage_calls", "audit_log"):
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4
    assert damaged.read_bytes().endswith(b"corrupt fixture")


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE audit_log SET category='system'",
        "UPDATE audit_log SET detail_json=detail_json-'request_id'",
        "UPDATE usage_calls SET enterprise_id='alpha' WHERE enterprise_id='beta'",
    ],
)
async def test_only_unambiguous_model_links_count(archive, change):
    src, _, _, cutoff, month, run = archive
    await seed(src, cutoff)
    await src.execute(change)
    [receipt] = await run("run")
    assert receipt["linked_pairs"] == 0
    [receipt] = await run("restore", month, "--expect-batch", receipt["batch"])
    assert receipt["linked_pairs"] == 0


async def test_recovery_requires_an_independently_saved_receipt(archive):
    src, restored, _, cutoff, month, run = archive
    await seed(src, cutoff)
    await run("run")
    await run("restore", month, ok=False)
    assert await restored.fetchval("SELECT count(*) FROM audit_log") == 0


async def test_cleaned_month_remains_pinned_across_storage_rollback(archive):
    src, restored, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [first] = await run("run", "--cleanup")
    await seed(src, cutoff)
    [second] = await run("run", "--cleanup")
    assert second["batch"] != first["batch"]
    # Keep the second batch offline while the mount shows the earlier snapshot.
    tail = root / month / second["batch"]
    saved = root / "offline-copy"
    tail.rename(saved)
    await run("run", ok=False)
    await seed(src, cutoff)
    await run("run", "--cleanup", ok=False)
    await run("restore", month, "--expect-batch", second["batch"], ok=False)
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 6
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 6
    assert await src.fetchval("SELECT batch FROM archive_checkpoints") == second["batch"]
    assert await restored.fetchval("SELECT count(*) FROM usage_calls") == 0
    saved.rename(tail)
    [third] = await run("run", "--cleanup")
    [recovered] = await run("restore", month, "--expect-batch", third["batch"])
    assert recovered["restored"] == {"usage_calls": 9, "audit_log": 9}


@pytest.mark.parametrize("table,damage", [("usage_calls", "missing"), ("audit_log", "same-size")])
async def test_idle_scan_verifies_payloads_before_reporting_success(archive, table, damage):
    src, restored, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [first] = await run("run", "--cleanup")
    await seed(src, cutoff)
    [tail] = await run("run", "--cleanup")
    payload = root / month / first["batch"] / table
    original = payload.read_bytes()
    if damage == "missing":
        payload.unlink()
    else:
        payload.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    failure = await run("run", ok=False)
    assert json.loads(failure)["reason"] == "file_checksum"
    assert await src.fetchval("SELECT batch FROM archive_checkpoints") == tail["batch"]
    assert await restored.fetchval("SELECT count(*) FROM audit_log") == 0
    if damage == "missing":
        assert not payload.exists()
    else:
        assert payload.read_bytes() != original and payload.stat().st_size == len(original)
    payload.write_bytes(original)
    # Filesystem verification needs no typed restore of historical rows.
    async with restored.transaction():
        await restored.execute("LOCK TABLE usage_calls, audit_log IN ACCESS EXCLUSIVE MODE")
        assert await run("run") == []


async def test_damaged_idle_month_blocks_other_months_cleanup(archive):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    [receipt] = await run("run", "--cleanup")
    payload = root / month / receipt["batch"] / "usage_calls"
    original = payload.read_bytes()
    payload.write_bytes(original[:-1])
    await src.execute("UPDATE usage_calls SET started_at=started_at-interval '2 months'")
    failure = await run("run", "--cleanup", ok=False)
    assert json.loads(failure)["reason"] == "file_checksum"
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 1
    assert [r[0] for r in await src.fetch("SELECT batch FROM archive_checkpoints")] == [
        receipt["batch"]
    ]
    payload.write_bytes(original)
    [retry] = await run("run", "--cleanup")
    assert retry["removed"] == {"audit_log": 0, "usage_calls": 1}


async def test_expected_final_receipt_detects_missing_tail(archive):
    src, restored, root, cutoff, month, run = archive
    await seed(src, cutoff)
    await run("run")
    await src.execute("UPDATE usage_calls SET total_tokens=99")
    [receipt] = await run("run")
    last = root / month / receipt["batch"]
    last.rename(last.with_name(".pending-hidden-by-drill"))
    await run("restore", month, "--expect-batch", receipt["batch"], ok=False)
    assert await restored.fetchval("SELECT count(*) FROM usage_calls") == 0
    last.with_name(".pending-hidden-by-drill").rename(last)
    [result] = await run("restore", month, "--expect-batch", receipt["batch"])
    assert result["batch"] == receipt["batch"]


async def test_restore_rejects_an_incomplete_permanent_readback(archive):
    src, restored, _, cutoff, month, run = archive
    await seed(src, cutoff)
    [receipt] = await run("run")
    await restored.execute("""CREATE FUNCTION skip_fixture() RETURNS trigger LANGUAGE plpgsql
        AS $$ BEGIN RETURN NULL; END $$; CREATE TRIGGER skip_fixture BEFORE INSERT ON audit_log
        FOR EACH ROW EXECUTE FUNCTION skip_fixture()""")
    await run("restore", month, "--expect-batch", receipt["batch"], ok=False)
    assert await restored.fetchval("SELECT count(*) FROM usage_calls") == 0


@pytest.mark.parametrize(
    "change", ["UPDATE audit_log SET detail_json='{}'", "UPDATE usage_calls SET enterprise_id=' '"]
)
async def test_unscoped_data_keeps_both_tables_online(archive, change):
    src, _, _, cutoff, _, run = archive
    await seed(src, cutoff)
    await src.execute(change)
    await run("run", "--cleanup", ok=False)
    for table in ("usage_calls", "audit_log"):
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4


async def test_unknown_delete_side_effect_cannot_remove_uncovered_data(archive):
    src, _, _, cutoff, _, run = archive
    await seed(src, cutoff)
    await src.execute("""CREATE TABLE dependent_fixture(audit_id bigint REFERENCES audit_log ON DELETE CASCADE);
        INSERT INTO dependent_fixture SELECT min(id) FROM audit_log""")
    await run("run", "--cleanup", ok=False)
    assert await src.fetchval("SELECT count(*) FROM dependent_fixture") == 1
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 4


async def test_cleanup_requires_the_exact_operator_switch(archive):
    src, _, _, cutoff, _, run = archive
    await seed(src, cutoff)
    await run("run", "--clean", ok=False)
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 4


async def test_unavailable_destination_preserves_online_data(archive):
    src, _, root, cutoff, _, run = archive
    await seed(src, cutoff)
    await run("run", "--cleanup", ok=False, extra_env={"ARCHIVE_MOUNT": str(root / "unmounted")})
    for table in ("usage_calls", "audit_log"):
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4


@pytest.mark.parametrize("update", [False, True], ids=["insert-during-copy", "update-during-copy"])
async def test_concurrent_writer_keeps_unverified_rows(archive, update):
    src, restored, _, cutoff, month, run = archive
    await seed(src, cutoff)
    async with restored.transaction():
        await restored.execute("LOCK TABLE usage_calls IN ACCESS EXCLUSIVE MODE")
        task = asyncio.create_task(run("run", "--cleanup", ok=not update))
        # Wait for the real verifier to block on the destination table after export.
        async with asyncio.timeout(10):
            while not await src.fetchval(
                "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE "
                "application_name='ajazz-monthly-archive' AND wait_event_type='Lock' AND datname=$1)",
                await restored.fetchval("SELECT current_database()"),
            ):
                await asyncio.sleep(0.02)
        if update:
            await src.execute("UPDATE usage_calls SET total_tokens=43 WHERE enterprise_id='beta'")
        else:
            await src.execute(
                "INSERT INTO audit_log(category,action,actor_id,actor_role,resource_type,result,"
                "detail_json,created_at) VALUES ('system','during','system','system','job','ok',"
                "'{\"enterprise_id\":\"alpha\"}', $1::timestamp - interval '1 day')",
                cutoff,
            )
    await task
    if update:
        assert (
            await src.fetchval("SELECT total_tokens FROM usage_calls WHERE enterprise_id='beta'")
            == 43
        )
        assert await src.fetchval("SELECT count(*) FROM audit_log") == 4
    else:
        assert await src.fetchval("SELECT count(*) FROM audit_log") == 2
        assert await src.fetchval("SELECT count(*) FROM audit_log WHERE action='during'") == 1
    [receipt] = await run("run", "--cleanup")
    await run("restore", month, "--expect-batch", receipt["batch"])
    if update:
        assert (
            await restored.fetchval(
                "SELECT total_tokens FROM usage_calls WHERE enterprise_id='beta'"
            )
            == 43
        )
    else:
        assert await restored.fetchval("SELECT count(*) FROM audit_log") == 4


async def test_cleanup_and_late_rows_recover_as_one_month(archive):
    src, restored, root, cutoff, month, run = archive
    await seed(src, cutoff)
    first = await run("run")
    assert await run("run") == first
    await run("run", "--cleanup")
    assert await run("run", "--cleanup") == []
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 1
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 1
    await src.execute(
        "INSERT INTO audit_log(category,action,actor_id,actor_role,resource_type,result,"
        "detail_json,created_at) VALUES ('system','late','system','system','job','ok',"
        "'{\"enterprise_id\":\"alpha\"}', $1::timestamp - interval '1 day')",
        cutoff,
    )
    [receipt] = await run("run", "--cleanup")
    assert len(list((root / month).iterdir())) == 2
    await run("restore", month, "--expect-batch", receipt["batch"])
    assert await restored.fetchval("SELECT count(*) FROM usage_calls") == 3
    assert await restored.fetchval("SELECT count(*) FROM audit_log") == 4


async def test_sample_month_restores_both_tables_and_scoped_links(archive):
    src, restored, _, cutoff, month, run = archive
    await seed(src, cutoff)
    receipts = await run("run")
    assert [row["month"] for row in receipts] == [month]
    assert receipts[0]["linked_pairs"] == 1
    [recovery] = await run("restore", month, "--expect-batch", receipts[0]["batch"])
    assert recovery["linked_pairs"] == 1
    counts = await restored.fetchrow(
        "SELECT (SELECT count(*) FROM usage_calls), (SELECT count(*) FROM audit_log)"
    )
    assert tuple(counts) == (3, 3)
    links = await restored.fetch("""SELECT u.enterprise_id FROM usage_calls u JOIN audit_log a
        ON u.enterprise_id = a.detail_json->>'enterprise_id' AND u.request_id::text = a.request_id""")
    assert [r[0] for r in links] == ["alpha"]
    for table in ("audit_log", "usage_calls"):
        assert (
            await restored.fetchval(f"SELECT count(*) FROM {table} WHERE request_id IS NULL") == 1
        )
        assert await src.fetchval(f"SELECT count(*) FROM {table}") == 4


def sessions_dependency(sessions):
    async def connection():
        async with sessions() as session:
            yield session
    return connection


@pytest.mark.parametrize("historical", ["null", "random"])
async def test_observed_denial_opens_after_two_table_restore(archive, services, monkeypatch, historical):
    from ajazz_admin.services import usage as usage_reports
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.contracts.usage import UsageEvent
    from ajazz_workbench.db import get_db_session
    from ajazz_workbench.main import api
    from ajazz_workbench.repositories.usage import UsageRepository
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from test_admin import client, configured, login, settings

    src, restored, _, cutoff, month, run = archive
    tenant = services[1]
    old = uuid4() if historical == "random" else None
    observed = [uuid4(), uuid4()]
    ambiguous, foreign_only = uuid4(), uuid4()
    refused = []
    event = UsageEvent(enterprise_id=tenant, employee_id=uuid4(), department_id=uuid4(),
                       call_id=uuid4(), model_id="verified-model", status="rejected", dispatched=False,
                       error_category="quota_rejected", request_id=old, schema_version=2 if old else 1,
                       started_at=cutoff.replace(tzinfo=UTC) - timedelta(minutes=1))
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(tenant)))
    class ReportClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cutoff.replace(tzinfo=UTC).astimezone(tz)

    # Limit the list clock to the sample month. The archive still uses real DB time.
    monkeypatch.setattr(usage_reports, "datetime", ReportClock)
    ids = []
    before = []
    for database in (src, restored):
        name = await database.fetchval("SELECT current_database()")
        engine = create_async_engine(f"postgresql+asyncpg://postgres@127.0.0.1/{name}")
        sessions = async_sessionmaker(engine)

        monkeypatch.setitem(api.dependency_overrides, get_db_session, sessions_dependency(sessions))
        try:
            if database is src:
                async with sessions.begin() as session:
                    deliveries = [(event, rid) for rid in [old, *observed, ambiguous, observed[0]]]
                    other = event.model_copy(update={"enterprise_id": tenant + "-other"})
                    deliveries += [(other, rid) for rid in [None, *observed, foreign_only]]
                    deliveries.append((event.model_copy(update={"call_id": uuid4()}), ambiguous))
                    for index, (call, rid) in enumerate(deliveries):
                        await UsageRepository.apply_delivery(
                            session, call.model_copy(update={"request_id": rid, "schema_version": 2 if rid else 1}),
                            event_id=str(uuid4()), stream_id=f"{index + 1}-0",
                        )
                saved = await src.fetchval("SELECT denial_request_ids FROM usage_calls WHERE enterprise_id=$1 AND call_id=$2",
                                           tenant, event.call_id)
                assert saved == sorted([*observed, ambiguous])
                for scope, rid in [(tenant, rid) for rid in [*observed, ambiguous, foreign_only]] + [(tenant + "-other", observed[0])]:
                    record = await src.fetchval("""INSERT INTO audit_log(category,action,actor_id,actor_role,
                        resource_type,resource_id,result,detail_json,request_id,created_at)
                        VALUES ('model','call','system','system','model','verified-model','rejected',
                        jsonb_build_object('enterprise_id',$1::text,'request_id',$2::text),$2,$3) RETURNING id""",
                                                scope, str(rid), event.started_at)
                    if scope == tenant and rid in observed:
                        ids.append(record)
                    else:
                        refused.append(record)
            else:
                # A genuine receipt can outlive a damaged ledger update. Refuse to archive
                # or clean that source row even if the file and its hash agree with it.
                await src.execute("UPDATE usage_calls SET denial_request_ids=$1 WHERE call_id=$2 AND enterprise_id=$3",
                                  observed[:1], event.call_id, tenant)
                failure = await run("run", "--cleanup", ok=False)
                assert json.loads(failure)["reason"] == "missing_denial_link"
                assert await src.fetchval("SELECT count(*) FROM usage_calls") == 3
                await src.execute("UPDATE usage_calls SET denial_request_ids=$1 WHERE call_id=$2 AND enterprise_id=$3",
                                  sorted([*observed, ambiguous]), event.call_id, tenant)
                [receipt] = await run("run", "--cleanup")
                [recovery] = await run("restore", month, "--expect-batch", receipt["batch"])
                expected_pairs = "".join(f"{audit_id}\t{tenant}\t{rid}\t{event.call_id}\n"
                                         for audit_id, rid in zip(ids, observed, strict=True))
                expected_pairs += f"{refused[-1]}\t{tenant}-other\t{observed[0]}\t{event.call_id}\n"
                for proof in (receipt, recovery):
                    assert proof["linked_pairs"] == 3
                    assert proof["linked_pairs_sha256"] == hashlib.sha256(expected_pairs.encode()).hexdigest()
                assert await restored.fetchval("SELECT count(*) FROM usage_projection_receipts") == 0
            assert await database.fetchval("SELECT request_id FROM usage_calls WHERE enterprise_id=$1 AND call_id=$2", tenant, event.call_id) == old
            async with client() as admin:
                assert (await admin.get(f"audit/{ids[0]}/call")).status_code == 401
                assert (await login(admin)).status_code == 200
                for audit_id in refused:
                    assert (await admin.get(f"audit/{audit_id}/call")).status_code == 404
                response = await admin.get("calls", params={"call_id": str(event.call_id)})
                assert response.status_code == 200, response.text
                [listed] = response.json()["items"]
                assert listed["request_id"] == (str(old) if old else None)
                assert "denial_request_ids" not in listed
                for index, audit_id in enumerate(ids):
                    response = await admin.get(f"audit/{audit_id}/call")
                    assert response.status_code == 200, response.text
                    detail = response.json()
                    assert (detail["call_id"], detail["request_id"], detail["error_category"]) == (
                        str(event.call_id), str(observed[index]), "quota_rejected")
                    assert "denial_request_ids" not in detail
                    if database is src:
                        before.append(detail)
                    else:
                        assert detail == before[index]
        finally:
            await engine.dispose()


async def test_original_format_one_and_late_alias_restore_as_one_chain(archive):
    src, restored, root, _, _, run = archive
    # COPY files and snapshot produced by the 0239da22 format-one writer at schema 0014.
    # Only the source identity in the outer fixture is bound to this disposable database.
    fixture = Path(__file__).parent / "fixtures/archive-v1"
    snapshot = json.loads((fixture / "snapshot.json").read_bytes())
    snapshot["source"] = (root / "source").read_text().strip()
    manifest = (json.dumps({"previous": None, "snapshot": snapshot}, sort_keys=True) + "\n").encode()
    first = "00000001-" + hashlib.sha256(manifest).hexdigest()
    month = snapshot["month"]
    folder = root / month / first
    folder.mkdir(parents=True)
    original = {t: (fixture / t).read_bytes() for t in ("usage_calls", "audit_log")}
    original["manifest.json"] = manifest
    for name, data in original.items():
        (folder / name).write_bytes(data)
    await src.execute("INSERT INTO archive_checkpoints VALUES ($1,$2,$3)",
                      date.fromisoformat(month + "-01"), root.name, first)
    [legacy] = await run("restore", month, "--expect-batch", first)
    assert (legacy["linked_pairs"], legacy["usage_legacy_null"]) == (1, 1)
    assert await restored.fetchval("SELECT count(*) FROM usage_calls WHERE denial_request_ids IS NOT NULL") == 0
    await restored.execute("TRUNCATE audit_log, usage_calls")
    rid = uuid4()
    await src.execute("""INSERT INTO usage_calls(enterprise_id,call_id,employee_id,department_id,started_at,
        model_id,dispatched,status,usage_status,denial_request_ids) VALUES
        ('new',gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),'2001-01-02','m',false,'rejected','unknown',$1)""",
                      [rid])
    await witness_alias(src, "new", await src.fetchval("SELECT call_id FROM usage_calls WHERE enterprise_id='new'"), rid)
    await src.execute("""INSERT INTO audit_log(category,action,actor_id,actor_role,resource_type,result,
        detail_json,request_id,created_at) VALUES ('model','call','system','system','model','rejected',
        jsonb_build_object('enterprise_id','new','request_id',$1::text),$1,'2001-01-02')""", str(rid))
    [late] = await run("run", "--cleanup")
    [combined] = await run("restore", month, "--expect-batch", late["batch"])
    assert combined["batches"] == 2 and combined["linked_pairs"] == 2
    assert combined["usage_legacy_null"] == 2
    assert original == {name: (folder / name).read_bytes() for name in original}
    assert json.loads((root / month / late["batch"] / "manifest.json").read_bytes())["previous"] == first


async def test_migration_promotes_only_actual_matching_denial_receipts(archive):
    src, _, _, cutoff, _, _ = archive
    name = await src.fetchval("SELECT current_database()")
    env = os.environ | {"DATABASE_URL": f"postgresql+asyncpg://postgres@127.0.0.1/{name}"}

    async def migrate(*args):
        process = await asyncio.create_subprocess_exec(sys.executable, "-m", "alembic", *args, env=env)
        assert await process.wait() == 0

    await migrate("downgrade", "0014_usage_denial_links")
    key, employee, department = uuid4(), uuid4(), uuid4()
    original, first, second = uuid4(), uuid4(), uuid4()
    await src.executemany("""INSERT INTO usage_calls(enterprise_id,call_id,employee_id,department_id,started_at,
        model_id,dispatched,status,usage_status,request_id) VALUES ($1,$2,$3,$4,$5,'old',false,'rejected','unknown',$6)""",
        [(tenant, key, employee, department, cutoff.replace(tzinfo=UTC), rid)
         for tenant, rid in [("alpha", original), ("beta", None), ("reused", original)]])
    # Use the 0014 PostgreSQL expression, before any function from 0015 exists.
    for index, (tenant, rid) in enumerate([("alpha", first), ("alpha", second), ("alpha", first),
                                          ("alpha", original), ("beta", None), ("reused", second)]):
        await src.execute("""INSERT INTO usage_projection_receipts
            (enterprise_id,event_id,stream_id,call_id,denial_request_id,denial_witness)
            SELECT enterprise_id,$2,$2,call_id,$3,sha256(convert_to(jsonb_build_array(employee_id,department_id,
            model_id,error_category,status,request_id,extract(epoch FROM started_at))::text,'UTF8'))
            FROM usage_calls WHERE enterprise_id=$1""", tenant, f"{index+1}-0", rid)
    await src.execute("UPDATE usage_calls SET model_id='replacement' WHERE enterprise_id='reused'")
    await migrate("upgrade", "head")
    rows = await src.fetch("SELECT enterprise_id,request_id,denial_request_ids FROM usage_calls ORDER BY enterprise_id")
    assert [tuple(r) for r in rows] == [("alpha", original, sorted([first, second])),
                                        ("beta", None, None), ("reused", original, None)]


async def witness_alias(db, tenant, call_id, alias):
    await db.execute("""INSERT INTO usage_projection_receipts
        (enterprise_id,event_id,stream_id,call_id,denial_request_id,denial_witness)
        SELECT enterprise_id,$3,'1-0',call_id,$4,public.usage_denial_witness(u)
        FROM usage_calls u WHERE enterprise_id=$1 AND call_id=$2""", tenant, call_id, str(uuid4()), alias)


@pytest.mark.parametrize("damage", ["stale", "extra", "contradictory", "no-receipts", "foreign-receipt", "wrong-call"])
async def test_source_refuses_unverified_saved_denial_alias(archive, damage):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    key = await src.fetchval("SELECT call_id FROM usage_calls WHERE enterprise_id='alpha' AND request_id IS NOT NULL")
    alias = uuid4()
    await src.execute("UPDATE usage_calls SET status='rejected',dispatched=false,denial_request_ids=$1 WHERE call_id=$2",
                      [alias], key)
    if damage != "no-receipts":
        await witness_alias(src, "alpha", key, alias)
    if damage == "stale":
        await src.execute("UPDATE usage_calls SET started_at=started_at-interval '1 second' WHERE call_id=$1", key)
    elif damage == "extra":
        await src.execute("UPDATE usage_calls SET denial_request_ids=array_append(denial_request_ids,$1) WHERE call_id=$2",
                          uuid4(), key)
    elif damage == "foreign-receipt":
        await src.execute("UPDATE usage_projection_receipts SET enterprise_id='beta' WHERE call_id=$1", key)
    elif damage == "wrong-call":
        await src.execute("UPDATE usage_projection_receipts SET call_id=gen_random_uuid() WHERE call_id=$1", key)
    elif damage == "contradictory":
        await witness_alias(src, "alpha", key, alias)
        await src.execute("UPDATE usage_projection_receipts SET denial_witness=NULL WHERE event_id=(SELECT min(event_id) FROM usage_projection_receipts)")
    failure = await run("run", "--cleanup", ok=False)
    assert json.loads(failure)["reason"] == "unverified_denial_link"
    assert await src.fetchval("SELECT count(*) FROM usage_calls") == 4
    assert await src.fetchval("SELECT count(*) FROM audit_log") == 4
    assert not (root / month).exists()


@pytest.mark.parametrize("outside", ["newer-canonical", "older-alias", "only-outside"])
async def test_monthly_snapshot_refuses_changed_scoped_resolution(archive, outside):
    src, _, root, cutoff, month, run = archive
    await seed(src, cutoff)
    original = await src.fetchrow("SELECT call_id,request_id FROM usage_calls WHERE enterprise_id='alpha' AND request_id IS NOT NULL")
    key, rid = original
    await src.execute("UPDATE usage_calls SET status='rejected',dispatched=false,request_id=NULL,denial_request_ids=$1 WHERE call_id=$2",
                      [rid], key)
    await witness_alias(src, "alpha", key, rid)
    if outside == "only-outside":
        await src.execute("UPDATE audit_log SET created_at=$1 WHERE category='model' AND detail_json->>'enterprise_id'='alpha' AND request_id IS NOT NULL", cutoff.replace(tzinfo=UTC))
    else:
        when = cutoff.replace(tzinfo=UTC) - timedelta(days=60) if outside == "older-alias" else cutoff.replace(tzinfo=UTC)
        extra = await src.fetchval("""INSERT INTO usage_calls(enterprise_id,call_id,employee_id,department_id,started_at,
            model_id,dispatched,status,usage_status,request_id,denial_request_ids) VALUES
            ('alpha',gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),$1,'other',false,'rejected','unknown',$2,$3) RETURNING call_id""",
            when, rid if outside == "newer-canonical" else None, [rid] if outside == "older-alias" else None)
        if outside == "older-alias":
            await witness_alias(src, "alpha", extra, rid)
    count = await src.fetchval("SELECT count(*) FROM usage_calls")
    for arguments in [("run",), ("run", "--cleanup")]:
        failure = await run(*arguments, ok=False)
        assert json.loads(failure)["reason"] == "cross_month_link"
        assert await src.fetchval("SELECT count(*) FROM usage_calls") == count
        assert await src.fetchval("SELECT count(*) FROM audit_log") == 4
        assert await src.fetchval("SELECT count(*) FROM archive_checkpoints") == 0
        assert not (root / month).exists()


async def test_cross_month_check_ignores_other_tenants_and_unrelated_audits(archive):
    src, restored, _, cutoff, month, run = archive
    await seed(src, cutoff)
    # Same UUID, different tenant and month. Alpha still has one exact match.
    await src.execute("UPDATE usage_calls SET started_at=$1 WHERE enterprise_id='beta'", cutoff.replace(tzinfo=UTC))
    # Both competing calls are still online. The expired system and malformed model
    # summaries below cannot promote their UUID to an affected model lookup.
    rid = uuid4()
    await src.execute("""INSERT INTO usage_calls(enterprise_id,call_id,employee_id,department_id,started_at,
        model_id,dispatched,status,usage_status,request_id)
        SELECT 'online',gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),now()-delta,'m',true,'ok','known',$1
        FROM (VALUES (interval '0'),(interval '2 months')) d(delta)""", rid)
    await src.execute("""INSERT INTO audit_log(category,action,actor_id,actor_role,resource_type,result,
        detail_json,request_id,created_at) SELECT category,'call','system','system','model','ok',
        jsonb_build_object('enterprise_id','online','request_id',detail),$1,stamp FROM (VALUES
        ('model',$1::text,now()),('system',$1,$2::timestamptz),('model','mismatch',$2)) d(category,detail,stamp)""",
        str(rid), cutoff.replace(tzinfo=UTC)-timedelta(days=1))
    [receipt] = await run("run", "--cleanup")
    [readback] = await run("restore", month, "--expect-batch", receipt["batch"])
    assert readback["linked_pairs"] == receipt["linked_pairs"] == 1
    assert await restored.fetchval("SELECT count(*) FROM usage_projection_receipts") == 0
