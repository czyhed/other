"""Prepare a NEW candidate from an OFFLINE SNAPSHOT of a Windows employee database.

No install, no swap and no live gateway calls. Copy the stopped workspace's state.db
and any matching -wal to a private folder outside that workspace. Supply that snapshot,
its original --owner-home, and an unused output filename in a private recovery folder.
The result contains private employee data: never place it in the distribution ZIP.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path, PureWindowsPath

PREFIX = 'gateway.local_policy.v1:'
OLD = 'agent:main:local:dm:'
NEW = 'agent:employee:local:dm:'


def require(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def verify_origin(origin, sid, principal):
    require(isinstance(origin, dict) and 'profile' not in origin
            and (origin.get('platform'), origin.get('chat_type'), origin.get('chat_id'), origin.get('user_id'))
            == ('local', 'dm', sid, principal), 'Not an unscoped local employee origin')


def verify_auxiliary(db, old, new):
    # A claim outside this narrow incident requires its own compatibility analysis.
    for table in ('conversation_generations', 'delivery_obligations', 'gateway_hygiene_state'):
        if db.execute('SELECT 1 FROM sqlite_schema WHERE type="table" AND name=?', (table,)).fetchone():
            require(not db.execute(f'SELECT 1 FROM {table} WHERE session_key IN (?,?)', (old, new)).fetchone(),
                    'Additional live route ownership requires manual review')


def repair_receipt(db, key, owner_home):
    # Do not deserialize the policy, credential references, entire sessions row or any messages.
    fields = ('profile_id', 'principal_id', 'request_id', 'session_id', 'route', 'entry.session_id',
              'entry.session_key', 'entry.origin', 'lineage', 'legacy_session_id')
    select = ','.join(f"json_extract(value,'$.{field}')" for field in fields)
    home, principal, request, sid, old, target, entry_key, origin, lineage, legacy = db.execute(
        f'SELECT {select} FROM state_meta WHERE key=?', (key,)).fetchone()
    expected = 'local-' + hashlib.sha256(json.dumps([home, principal, request], separators=(',', ':')).encode()).hexdigest()
    require(PureWindowsPath(home) == owner_home and sid == expected and key == PREFIX + sid,
            'Receipt does not prove this employee home owns this session')
    require(legacy is None and target == sid and (lineage is None or json.loads(lineage) == [sid])
            and old == entry_key == OLD + sid, 'Refusing a legacy ID, nontrivial lineage or mixed receipt')
    verify_origin(json.loads(origin), sid, principal)
    new = NEW + sid
    sessions = db.execute('SELECT id,session_key,profile_name,user_id,chat_id,chat_type,origin_json,parent_session_id '
                          'FROM sessions WHERE id=? OR session_key IN (?,?) OR parent_session_id=?',
                          (sid, old, new, sid)).fetchall()
    require(len(sessions) == 1 and sessions[0][:6] == (sid, old, 'employee', principal, sid, 'dm')
            and sessions[0][7] is None, 'Missing, foreign, compressed or conflicting session row')
    verify_origin(json.loads(sessions[0][6]), sid, principal)
    routes = db.execute("SELECT scope,session_key,json_extract(entry_json,'$.session_key'),"
                        "json_extract(entry_json,'$.session_id'),json_extract(entry_json,'$.origin') "
                        'FROM gateway_routing WHERE session_key IN (?,?)', (old, new)).fetchall()
    require(any(row[0] == '' for row in routes), 'Missing authoritative routing row')
    for _, route, embedded_route, target, origin in routes:
        require((route, embedded_route, target) == (old, old, sid), 'Conflicting routing index')
        verify_origin(json.loads(origin), sid, principal)
    verify_auxiliary(db, old, new)
    db.execute("UPDATE state_meta SET value=json_set(value,'$.route',?,'$.entry.session_key',?,"
               "'$.entry.origin.profile','employee') WHERE key=?", (new, new, key))
    db.execute("UPDATE sessions SET session_key=?,origin_json=json_set(origin_json,'$.profile','employee') WHERE id=?",
               (new, sid))
    db.execute("UPDATE gateway_routing SET session_key=?,entry_json=json_set(entry_json,'$.session_key',?,"
               "'$.origin.profile','employee') WHERE session_key=?", (new, new, old))


def repair(db, owner):
    require(tuple(p.lower() for p in owner.parts[-3:]) == ('hermes', 'profiles', 'employee') and owner.is_absolute(),
            'Expected absolute original Windows hermes/profiles/employee home')
    require(db.execute('PRAGMA quick_check').fetchall() == [('ok',)], 'SQLite structural check failed')
    db.execute('BEGIN IMMEDIATE')
    with db:
        keys = db.execute("SELECT key FROM state_meta WHERE key GLOB ? AND json_extract(value,'$.route') GLOB ?",
                          (PREFIX + '*', OLD + '*')).fetchall()
        for key, in keys:
            repair_receipt(db, key, owner)
        require(not db.execute('PRAGMA foreign_key_check').fetchone(), 'Foreign key check failed')
    return len(keys)


def make_candidate(snapshot, output, owner_home):
    owner = PureWindowsPath(owner_home)
    # Even a UNC/aliased real workspaces tree is not an acceptable snapshot or destination.
    for path in (snapshot.resolve(), output.resolve()):
        require('workspaces' not in [p.lower() for p in path.parts] and not PureWindowsPath(path).is_relative_to(owner),
                'Keep input and output outside the live workspaces tree')
    require(snapshot.name == 'state.db' and snapshot.is_file(), 'Supply a private snapshot named state.db')
    require(output.suffix.lower() == '.db', 'Output must be a new .db, not a SQLite sidecar')
    require(not any(os.path.lexists(str(output) + suffix) for suffix in ('', '-wal', '-shm', '-journal')),
            'Output and its SQLite sidecars must not exist')
    require(not snapshot.with_name('state.db-journal').exists(), 'Snapshot has an unresolved rollback journal')
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.offline-receipt-') as tmp:
        # Copy the WAL, not just the main file. SHM is transient, reconstructed in this private directory.
        target = Path(tmp) / 'state.db'
        for original in (snapshot, snapshot.with_name('state.db-wal')):
            if original.exists():
                shutil.copyfile(original, target.with_name(original.name))
        with closing(sqlite3.connect(target)) as db:
            require(db.execute('PRAGMA journal_mode=DELETE').fetchone() == ('delete',), 'Could not fold snapshot WAL')
            changed = repair(db, owner)
        # Link exclusively rather than replacing an existing candidate even in a name race.
        os.link(target, output)
    return changed


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('snapshot', type=Path)
    cli.add_argument('--owner-home', required=True)
    cli.add_argument('--output', required=True, type=Path)
    args = cli.parse_args()
    print(f'Repaired {make_candidate(args.snapshot, args.output, args.owner_home)} receipt(s) in NEW candidate only.')
