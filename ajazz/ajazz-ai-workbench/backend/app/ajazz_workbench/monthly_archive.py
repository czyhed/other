"""Archive expired UTC months and recover them on an explicitly designated database."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from contextlib import AsyncExitStack, nullcontext
from datetime import date
from pathlib import Path
from uuid import UUID

import asyncpg

# Stable ordering includes every part of each primary key.
TABLES = {
    "usage_calls": ("started_at", ("enterprise_id", "call_id")),
    "audit_log": ("created_at", ("id",)),
}
# The original positional COPY contract is immutable. SQL identifiers always come
# from these local definitions, including when reading a historical manifest.
LEGACY_COLUMNS = {
    "usage_calls": (
        ("enterprise_id", "character varying(256)"),
        ("call_id", "uuid"),
        ("employee_id", "uuid"),
        ("department_id", "uuid"),
        ("started_at", "timestamp with time zone"),
        ("model_id", "character varying(256)"),
        ("dispatched", "boolean"),
        ("status", "character varying"),
        ("duration_ms", "bigint"),
        ("error_category", "character varying"),
        ("input_tokens", "bigint"),
        ("output_tokens", "bigint"),
        ("total_tokens", "bigint"),
        ("usage_status", "character varying"),
        ("price_version", "character varying(100)"),
        ("input_usd_per_million", "numeric(18,8)"),
        ("output_usd_per_million", "numeric(18,8)"),
        ("cost_usd", "numeric(38,14)"),
        ("request_id", "uuid"),
        ("queue_wait_ms", "bigint"),
    ),
    "audit_log": (
        ("id", "bigint"),
        ("category", "character varying"),
        ("action", "character varying"),
        ("actor_id", "character varying"),
        ("actor_role", "character varying"),
        ("resource_type", "character varying"),
        ("resource_id", "character varying"),
        ("result", "character varying"),
        ("detail_json", "jsonb"),
        ("ip", "character varying"),
        ("request_id", "character varying"),
        ("created_at", "timestamp with time zone"),
    ),
}
CURRENT_COLUMNS = LEGACY_COLUMNS | {
    "usage_calls": (*LEGACY_COLUMNS["usage_calls"], ("denial_request_ids", "uuid[]")),
}
FORMATS = {1: LEGACY_COLUMNS, 2: CURRENT_COLUMNS}


IDENTITY = """SELECT system_identifier::text || '/' || oid::text FROM pg_control_system(),
    pg_database WHERE datname=current_database()"""
SETTINGS = {
    "timezone": "UTC",
    "DateStyle": "ISO, YMD",
    "IntervalStyle": "postgres",
    "client_encoding": "UTF8",
    "search_path": "pg_catalog,public,pg_temp",
    "lock_timeout": "5s",
    "row_security": "off",
    "application_name": "ajazz-monthly-archive",
}


class ArchiveError(Exception):
    """Only static diagnostic codes may leave this module."""


def require(condition, code):
    if not condition:
        raise ArchiveError(code)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def destination():
    mount = Path(os.environ["ARCHIVE_MOUNT"])
    dataset = str(UUID(os.environ["ARCHIVE_ID"]))
    root = mount / dataset
    require(
        mount.is_absolute()
        and mount.resolve() == mount
        and mount.is_mount()
        and mount != Path("/")
        and root.is_dir()
        and not root.is_symlink(),
        "destination",
    )
    marker = root / "source"
    require(marker.is_file() and not marker.is_symlink(), "source_marker")
    identity = marker.read_text().strip()
    require(re.fullmatch(r"[0-9]+/[0-9]+", identity), "source_marker")
    return root, identity


def batches(folder):
    if not folder.exists():
        return []
    require(folder.is_dir() and not folder.is_symlink(), "month_directory")
    result = []
    for child in sorted(folder.iterdir()):
        if child.name.startswith(".pending-"):
            continue  # interrupted publication, never read or removed
        require(
            re.fullmatch(r"[0-9]{8}-[0-9a-f]{64}", child.name)
            and child.is_dir()
            and not child.is_symlink()
            and int(child.name[:8]) == len(result) + 1,
            "batch_sequence",
        )
        result.append(child)
    return result


async def columns(db, table):
    rows = await db.fetch(
        """SELECT attname, format_type(atttypid,atttypmod) FROM pg_attribute
        WHERE attrelid=$1::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum""",
        "public." + table,
    )
    return [list(row) for row in rows]


async def export(db, table, relation, predicate="", path=None, *, version=2):
    contract = FORMATS[version][table]
    fields = ", ".join(name for name, _ in contract)
    checksum = hashlib.sha256()
    # asyncpg streams COPY, keeping a single month out of application memory.
    with path.open("wb") if path else nullcontext() as output:

        async def write(data):
            checksum.update(data)
            if output is not None:
                output.write(data)

        count = await db.copy_from_query(
            f"SELECT {fields} FROM {relation} {predicate} ORDER BY {', '.join(TABLES[table][1])}",
            output=write,
            format="text",
        )
    return {
        "rows": int(count.split()[1]),
        "sha256": checksum.hexdigest(),
        "columns": [list(column) for column in contract],
    }


async def summary(db, usage, audit, *, version=2):
    sources = f"WITH u AS ({usage}), a AS ({audit})"
    row = await db.fetchrow(sources + """ SELECT
        (SELECT count(*) FROM u WHERE request_id IS NULL) AS usage_legacy_null,
        (SELECT count(*) FROM a WHERE request_id IS NULL) AS audit_legacy_null,
        (SELECT count(*) FROM a WHERE jsonb_typeof(detail_json->'enterprise_id') IS DISTINCT
            FROM 'string' OR trim(detail_json->>'enterprise_id')='') +
        (SELECT count(*) FROM u WHERE trim(enterprise_id)='') AS unknown_scope""")
    require(row["unknown_scope"] == 0, "unknown_enterprise")
    # UNION counts a usage row once even when the same UUID occurs more than once.
    candidates = "SELECT enterprise_id, call_id, request_id FROM u WHERE request_id IS NOT NULL"
    if version == 2:
        candidates += " UNION SELECT enterprise_id, call_id, unnest(denial_request_ids) FROM u"
    pairs = sources + f""", candidates AS ({candidates}), unique_ids AS (
        SELECT enterprise_id, request_id FROM candidates GROUP BY enterprise_id, request_id
        HAVING count(*)=1)
        SELECT a.id, c.enterprise_id, c.request_id, c.call_id FROM candidates c
        JOIN unique_ids USING (enterprise_id, request_id)
        JOIN a ON a.detail_json->>'enterprise_id'=c.enterprise_id AND a.request_id=c.request_id::text
        WHERE a.category='model' AND a.detail_json->>'request_id'=a.request_id"""
    if version == 1:
        return dict(row, linked_pairs=await db.fetchval(f"SELECT count(*) FROM ({pairs}) p"))
    checksum = hashlib.sha256()

    async def hash_pairs(data):
        checksum.update(data)

    count = await db.copy_from_query(pairs + " ORDER BY a.id", output=hash_pairs, format="text")
    return dict(row, linked_pairs=int(count.split()[1]), linked_pairs_sha256=checksum.hexdigest())


def month_filter(table, month):
    # month is a date from PostgreSQL or date.fromisoformat(), never caller SQL.
    field = TABLES[table][0]
    return f"WHERE {field} >= DATE '{month}' AND {field} < DATE '{month}' + INTERVAL '1 month'"


async def check_monthly_resolution(db):
    # Run once against the original repeatable-read snapshot. Earlier deletions
    # in this same transaction would otherwise hide a competing call from later months.
    conflict = await db.fetchval("""WITH calls AS (
        SELECT enterprise_id, call_id, started_at, request_id FROM public.usage_calls WHERE request_id IS NOT NULL
        UNION ALL SELECT enterprise_id, call_id, started_at, unnest(denial_request_ids) FROM public.usage_calls
        WHERE denial_request_ids IS NOT NULL
    ), scope AS (
        SELECT enterprise_id, request_id, min(started_at) AS first_at, max(started_at) AS last_at,
               count(DISTINCT call_id) AS matches FROM calls GROUP BY enterprise_id, request_id
    ) SELECT EXISTS (
        SELECT FROM public.audit_log a JOIN scope s ON a.detail_json->>'enterprise_id'=s.enterprise_id
            AND a.request_id=s.request_id::text
        WHERE a.category='model' AND a.detail_json->>'request_id'=a.request_id
            AND least(a.created_at,s.first_at) < date_trunc('month',now()) - interval '12 months'
            AND (date_trunc('month',s.first_at) <> date_trunc('month',s.last_at)
                 OR (s.matches=1 AND date_trunc('month',s.first_at) <> date_trunc('month',a.created_at))))""")
    require(not conflict, "cross_month_link")


async def snapshot(db, month, spool, identity):
    # Restores need only the two ledgers. On the source, require each surviving
    # valid 0014 receipt for this month to be represented in the usage payload.
    missing = await db.fetchval(f"""SELECT EXISTS (
        SELECT FROM public.usage_calls u JOIN public.usage_projection_receipts r
        USING (enterprise_id, call_id) {month_filter("usage_calls", month)}
        AND u.status='rejected' AND r.denial_request_id IS NOT NULL
        AND r.denial_request_id IS DISTINCT FROM u.request_id
        AND r.denial_witness=public.usage_denial_witness(u)
        AND NOT coalesce(u.denial_request_ids @> ARRAY[r.denial_request_id], false))""")
    require(not missing, "missing_denial_link")
    # The two-table restore is authenticated by its independently pinned batch.
    # A source snapshot has no such authority: each saved alternate needs its own
    # scoped receipt, and all surviving witnesses for that row and UUID must agree.
    unverified = await db.fetchval(f"""SELECT EXISTS (
        SELECT FROM public.usage_calls u CROSS JOIN LATERAL unnest(u.denial_request_ids) alt(id)
        {month_filter("usage_calls", month)} AND (
            u.status <> 'rejected' OR alt.id IS NOT DISTINCT FROM u.request_id OR
            (SELECT bool_and(r.denial_witness IS NOT DISTINCT FROM public.usage_denial_witness(u))
             FROM public.usage_projection_receipts r WHERE r.enterprise_id=u.enterprise_id
               AND r.call_id=u.call_id AND r.denial_request_id=alt.id) IS NOT TRUE))""")
    require(not unverified, "unverified_denial_link")
    tables = {}
    queries = []
    for table in TABLES:
        relation = "public." + table
        predicate = month_filter(table, month)
        tables[table] = await export(db, table, relation, predicate, path=spool / table)
        queries.append(f"SELECT * FROM {relation} {predicate}")
    return {
        "format": 2,
        "source": identity,
        "month": month.strftime("%Y-%m"),
        "tables": tables,
        "readback": await summary(db, *queries),
    }


async def publish(writer, month, folder, spool, manifest, prior):
    space = os.statvfs(folder.parent)
    require(not space.f_flag & os.ST_RDONLY and space.f_bavail > 0, "destination_unwritable")
    if prior:
        last = read_manifest(prior[-1])
        if last["snapshot"] == manifest:
            # A previous run may have stopped between rename and directory fsync.
            sync_directory(folder)
            return prior[-1]
    else:
        folder.mkdir(exist_ok=True)
        sync_directory(folder.parent)
    payload_bytes = sum((spool / table).stat().st_size for table in TABLES)
    require(space.f_bavail * space.f_frsize > payload_bytes, "destination_capacity")
    pending = Path(tempfile.mkdtemp(prefix=".pending-", dir=folder))
    for table in TABLES:
        shutil.copyfile(spool / table, pending / table)
    record = {"previous": prior[-1].name if prior else None, "snapshot": manifest}
    encoded = (json.dumps(record, sort_keys=True) + "\n").encode()
    (pending / "manifest.json").write_bytes(encoded)
    for path in pending.iterdir():
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    sync_directory(pending)
    name = f"{len(prior) + 1:08}-{hashlib.sha256(encoded).hexdigest()}"
    # Autocommit the intended contents before rename. A retry can authenticate a
    # visible suffix even if source rows changed after the cleanup rolled back.
    await writer.execute(
        """INSERT INTO public.archive_publications (dataset_id, month, batch)
        VALUES ($1,$2,$3) ON CONFLICT DO NOTHING""",
        UUID(folder.parent.name),
        month,
        name,
    )
    pending.rename(folder / name)
    sync_directory(folder)
    return folder / name


def read_manifest(path):
    manifest = path / "manifest.json"
    require(not manifest.is_symlink() and manifest.is_file(), "manifest_checksum")
    raw = manifest.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == path.name[9:], "manifest_checksum")
    return json.loads(raw)


def verified_snapshot(path, month, identity, previous):
    """Authenticate a batch and its payload bytes without importing or rewriting them."""
    record = read_manifest(path)
    manifest = record["snapshot"]
    require(
        record["previous"] == previous
        and type(manifest["format"]) is int
        and manifest["format"] in FORMATS
        and manifest["source"] == identity
        and manifest["month"] == month.strftime("%Y-%m")
        and manifest["tables"].keys() == TABLES.keys(),
        "manifest_contract",
    )
    for table in TABLES:
        file = path / table
        expected = manifest["tables"][table]
        contract = FORMATS[manifest["format"]][table]
        require(expected["columns"] == [list(column) for column in contract], "archive_columns")
        require(
            not file.is_symlink() and file.is_file() and digest(file) == expected["sha256"],
            "file_checksum",
        )
    return manifest


async def load(db, path, month, identity, previous):
    manifest = verified_snapshot(path, month, identity, previous)
    version = manifest["format"]
    for table in TABLES:
        file = path / table
        expected = manifest["tables"][table]
        stage = "coverage_" + table
        await db.execute(
            f"CREATE TEMP TABLE IF NOT EXISTS {stage} "
            f"(LIKE public.{table} INCLUDING INDEXES) ON COMMIT DROP"
        )
        await db.execute(f"TRUNCATE pg_temp.{stage}")
        fields = [name for name, _ in FORMATS[version][table]]
        await db.copy_to_table(stage, schema_name="pg_temp", columns=fields, source=file, format="text")
        actual = await export(db, table, "pg_temp." + stage, version=version)
        require(expected == actual, "restored_rows")
        inside = await db.fetchval(
            f"SELECT count(*) FROM pg_temp.{stage} {month_filter(table, month)}"
        )
        require(inside == actual["rows"], "restored_month")
    proof = await summary(db, *(f"SELECT * FROM pg_temp.coverage_{t}" for t in TABLES), version=version)
    require(proof == manifest["readback"], "restored_links")
    return manifest


async def connect(stack, role):
    db = await asyncpg.connect(os.environ[f"ARCHIVE_{role}_DSN"], server_settings=SETTINGS)
    stack.push_async_callback(db.close)
    for table, contract in CURRENT_COLUMNS.items():
        require(await columns(db, table) == [list(column) for column in contract], "database_columns")
    return db


async def restore_month(restore, root, identity, args):
    month = date.fromisoformat(args.month + "-01")
    chain = batches(root / month.strftime("%Y-%m"))
    require(chain, "missing_month")
    require(args.expect_batch, "expected_batch_required")
    require(chain[-1].name == args.expect_batch, "unexpected_batch")
    # Dedicated restore DB, empty migrated tables. All batches commit together.
    await restore.execute("LOCK TABLE public.usage_calls, public.audit_log IN EXCLUSIVE MODE")
    for table in TABLES:
        require(
            not await restore.fetchval(f"SELECT EXISTS(SELECT FROM public.{table})"),
            "restore_not_empty",
        )
    previous = None
    for path in chain:
        proof = await load(restore, path, month, identity, previous)
        previous = path.name
        for table, (_, keys) in TABLES.items():
            join = " AND ".join(f"t.{k}=s.{k}" for k in keys)
            await restore.execute(
                f"DELETE FROM public.{table} t USING pg_temp.coverage_{table} s WHERE {join}"
            )
            await restore.execute(
                f"INSERT INTO public.{table} SELECT * FROM pg_temp.coverage_{table}"
            )
            matches = f"WHERE EXISTS (SELECT FROM pg_temp.coverage_{table} s WHERE {join})"
            readback = await export(restore, table, f"public.{table} t", matches, version=proof["format"])
            if table == "usage_calls" and proof["format"] == 1:
                require(not await restore.fetchval(
                    f"SELECT EXISTS(SELECT FROM public.usage_calls t {matches} AND denial_request_ids IS NOT NULL)"
                ), "permanent_readback")
            require(readback == proof["tables"][table], "permanent_readback")
    counts = {t: await restore.fetchval(f"SELECT count(*) FROM public.{t}") for t in TABLES}
    return [
        {
            "month": args.month,
            "batches": len(chain),
            "batch": chain[-1].name,
            "restored": counts,
            **await summary(restore, *(f"SELECT * FROM public.{t}" for t in TABLES)),
        }
    ]


async def check_delete_effects(source):
    await source.execute("LOCK TABLE public.usage_calls, public.audit_log IN ROW EXCLUSIVE MODE")
    for table in TABLES:
        side_effect = await source.fetchval(
            """SELECT EXISTS (
            SELECT FROM pg_trigger WHERE tgrelid=$1::regclass AND NOT tgisinternal
            UNION ALL SELECT FROM pg_constraint WHERE confrelid=$1::regclass AND contype='f'
            UNION ALL SELECT FROM pg_rewrite WHERE ev_class=$1::regclass
            UNION ALL SELECT FROM pg_inherits WHERE inhparent=$1::regclass
            UNION ALL SELECT FROM pg_class WHERE oid=$1::regclass AND relkind <> 'r')""",
            "public." + table,
        )
        require(not side_effect, "unknown_delete_effect")


async def checked_batches(source, root, month):
    prior = batches(root / month.strftime("%Y-%m"))
    checkpoint = await source.fetchrow(
        "SELECT dataset_id, batch FROM public.archive_checkpoints WHERE month=$1", month
    )
    names = [path.name for path in prior]
    verified = 0
    if checkpoint:
        require(str(checkpoint["dataset_id"]) == root.name, "checkpoint_dataset")
        require(checkpoint["batch"] in names, "checkpoint_history")
        verified = names.index(checkpoint["batch"]) + 1
    if suffix := names[verified:]:
        registered = await source.fetchval(
            """SELECT count(*) FROM public.archive_publications
            WHERE dataset_id=$1 AND month=$2 AND batch=ANY($3::text[])""",
            UUID(root.name),
            month,
            suffix,
        )
        require(registered == len(suffix), "unregistered_history")
    return prior


async def archive_month(source, restore, writer, root, identity, month, cleanup):
    folder = root / month.strftime("%Y-%m")
    prior = await checked_batches(source, root, month)
    previous = None
    for path in prior:
        await load(restore, path, month, identity, previous)
        previous = path.name
    with tempfile.TemporaryDirectory() as work:
        manifest = await snapshot(source, month, Path(work), identity)
        published = await publish(writer, month, folder, Path(work), manifest, prior)
    parent = prior[-2].name if len(prior) > 1 else None
    if not prior or published != prior[-1]:
        parent = previous
    proof = await load(restore, published, month, identity, parent)
    require(proof == manifest, "source_readback")
    removed = {}
    if cleanup:
        # Re-import the published files into this transaction. A changed online row
        # causes a serialization failure; an insert after our snapshot stays online.
        require(destination() == (root, identity), "destination_changed")
        require(await load(source, published, month, identity, parent) == proof, "cleanup_readback")
        for table, (_, keys) in TABLES.items():
            join = " AND ".join(f"t.{k}=s.{k}" for k in keys)
            status = await source.execute(
                f"DELETE FROM public.{table} t "
                f"USING pg_temp.coverage_{table} s WHERE {join} AND to_jsonb(t)=to_jsonb(s)"
            )
            removed[table] = int(status.split()[1])
            require(removed[table] == proof["tables"][table]["rows"], "cleanup_coverage")
    stored = await source.fetchval(
        """INSERT INTO public.archive_checkpoints (month, dataset_id, batch) VALUES ($1,$2,$3)
        ON CONFLICT (month) DO UPDATE SET batch=excluded.batch
        RETURNING batch""",
        month,
        UUID(root.name),
        published.name,
    )
    require(stored == published.name, "checkpoint_write")
    return {
        "month": manifest["month"],
        "batch": published.name,
        "removed": removed,
        "rows": {t: proof["tables"][t]["rows"] for t in TABLES},
        **proof["readback"],
    }


async def operate(args):
    root, identity = destination()
    async with AsyncExitStack() as stack:
        restore = await connect(stack, "RESTORE")
        marker = await restore.fetchval("""SELECT shobj_description(oid,'pg_database') FROM
              pg_database WHERE datname=current_database()""")
        require(
            marker == "ajazz-archive-restore:" + root.name
            and await restore.fetchval(IDENTITY) != identity,
            "restore_identity",
        )
        if args.command == "restore":
            await stack.enter_async_context(restore.transaction())
            return await restore_month(restore, root, identity, args)

        source = await connect(stack, "SOURCE")
        require(await source.fetchval(IDENTITY) == identity, "source_identity")
        require(await source.fetchval("SELECT pg_try_advisory_lock(73105210)"), "archive_running")
        writer = await connect(stack, "SOURCE")
        require(await writer.fetchval(IDENTITY) == identity, "source_identity")
        await stack.enter_async_context(source.transaction(isolation="repeatable_read"))
        # Finish the isolated restore transaction before the source transaction commits.
        await stack.enter_async_context(restore.transaction())
        if args.cleanup:
            await check_delete_effects(source)
        months = await source.fetch("""WITH dates AS (SELECT started_at AS ts FROM public.usage_calls
            UNION ALL SELECT created_at FROM public.audit_log)
            SELECT DISTINCT date_trunc('month',ts)::date AS m FROM dates
            WHERE ts < date_trunc('month',now()) - interval '12 months' ORDER BY m""")
        if months:
            await check_monthly_resolution(source)
        results = []
        for (month,) in months:
            results.append(
                await archive_month(source, restore, writer, root, identity, month, args.cleanup)
            )
        # Check the bytes still on disk before committing, including months no
        # longer scheduled by either source table. No historical COPY is needed.
        require(destination() == (root, identity), "destination_changed")
        for (month,) in await source.fetch("SELECT month FROM public.archive_checkpoints"):
            previous = None
            for path in await checked_batches(source, root, month):
                verified_snapshot(path, month, identity, previous)
                previous = path.name
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", allow_abbrev=False).add_argument("--cleanup", action="store_true")
    recovery = sub.add_parser("restore", allow_abbrev=False)
    recovery.add_argument("month")
    recovery.add_argument("--expect-batch")
    try:
        for receipt in asyncio.run(operate(parser.parse_args())):
            print(json.dumps(receipt, sort_keys=True))
    except Exception as exc:  # noqa: BLE001 - sanitize every CLI failure before logging
        # Database and OS error messages can contain DSNs, rows or local paths.
        print(
            json.dumps(
                {
                    "event": "archive_failed",
                    "reason": str(exc) if isinstance(exc, ArchiveError) else type(exc).__name__,
                }
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
