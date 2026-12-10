"""Windows release probe: synthetic-only standalone -> multiplex session restore using RC1.

Run with the pinned Windows python.exe -I -B -S THIS.py <extracted agent-payload>.
No gateway/UI/network launch, no profile data read. Every store lives under a new temp root.
"""
import argparse
import asyncio
import os
import shutil
import site
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace


def probe(root, payload):
    profile = root / 'hermes/profiles/employee'
    profile.mkdir(parents=True)
    os.environ.update(HERMES_HOME=str(profile), HERMES_RUNTIME_DIR=str(root / 'runtime'),
                      USERPROFILE=str(root), LOCALAPPDATA=str(root / 'local'), APPDATA=str(root / 'roaming'))
    sys.path.insert(0, str(payload / 'hermes-agent'))
    site.addsitedir(str(payload / 'venv/Lib/site-packages'))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from lite_receipt_repair import make_candidate
    from gateway.config import GatewayConfig
    from gateway.session import SessionStore
    from gateway.session_authorities import SessionAuthorities
    from gateway.session_authority import SessionAuthority
    from gateway.session_controls import AuthorityConnection
    from gateway.session_local import create_local_session
    from gateway.session_local_recovery import prepare_local_session
    from persistence_assembly import close_stores_under

    def owner(multi):
        cfg = GatewayConfig()
        cfg.multiplex_profiles = multi
        store = SessionStore(profile / 'sessions', cfg)
        runner = SimpleNamespace(session_store=store, _session_db=store.persistence, adapters={}, _draining=False,
                                 _cached_agent_for=lambda route: None, _adapter_for_source=lambda source: None)
        name = 'multiplex' if multi else 'standalone'
        authority = SessionAuthority(runner, profile_id=str(profile), instance_id=name, persistence=store.persistence,
                                     epoch=store.persistence.runtime.begin_epoch(instance_id=name))
        runner.session_authorities = SessionAuthorities(root / 'hermes' if multi else profile, multiplexed=multi)
        runner.session_authorities.add(profile, authority, name='employee')
        return authority

    first = owner(False)
    connection = AuthorityConnection(first, object(), {'user_id': 'fixture-owner'})
    ref = create_local_session(first, connection.actor, {'request_id': 'fixture-request', 'source': 'tui',
                               'cwd': str(root), 'model': 'fixture-model', 'toolsets': []})
    sid = ref.session_id
    original_policy = first.persistence.bindings.receipt(sid).policy
    close_stores_under(profile)
    second = owner(True)
    sibling_connection = AuthorityConnection(second, object(), {'user_id': 'fixture-owner'})
    sibling = create_local_session(second, sibling_connection.actor, {'request_id': 'new-fixture', 'source': 'gui',
                                   'cwd': str(root), 'model': 'fixture-model', 'toolsets': []}).session_id
    untouched = second.persistence.bindings.receipt(sibling)
    try:
        prepare_local_session(second, sid)
    except Exception as exc:
        assert getattr(exc, 'reason', None) == 'storage_unavailable' and str(exc.__cause__) == 'route mismatch'
        print('RED: RC1 refused the standalone receipt under multiplex ownership (route mismatch)')
    else:
        raise AssertionError('Missing original failure')
    close_stores_under(profile)
    db = profile / 'state.db'
    with closing(sqlite3.connect(db)) as con, con:
        # Preserve a synthetic transcript independent of the route metadata.
        con.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES(?, 'user', 'synthetic history', 1)", (sid,))
    before = db.read_bytes()
    snapshot_dir = root / 'private-backup'
    snapshot_dir.mkdir()
    snapshot = snapshot_dir / 'state.db'
    shutil.copyfile(db, snapshot)
    try:
        make_candidate(snapshot, root / 'wrong.db', str(root / 'other/hermes/profiles/employee'))
    except ValueError as exc:
        assert 'does not prove' in str(exc) and not (root / 'wrong.db').exists()
    else:
        raise AssertionError('Foreign home was accepted')
    out = root / 'candidate.db'
    assert make_candidate(snapshot, out, str(profile)) == 1
    assert snapshot.read_bytes() == db.read_bytes() == before
    candidate_dir = root / 'second-backup'
    candidate_dir.mkdir()
    shutil.copyfile(out, candidate_dir / 'state.db')
    assert make_candidate(candidate_dir / 'state.db', root / 'repeat.db', str(profile)) == 0
    with closing(sqlite3.connect(snapshot)) as con, con:
        con.execute("INSERT INTO gateway_routing(scope, session_key, entry_json, updated_at) SELECT scope, replace(session_key,'agent:main:', 'agent:employee:'), entry_json, updated_at FROM gateway_routing WHERE scope='' AND session_key LIKE 'agent:main:%' ")
    blocked = root / 'blocked.db'
    try:
        make_candidate(snapshot, blocked, str(profile))
    except ValueError as exc:
        assert 'Conflicting routing' in str(exc) and not blocked.exists()
    else:
        raise AssertionError('Conflicting destination not refused')
    # This is the freshly generated, synthetic, closed test home, never an employee workspace.
    shutil.copyfile(out, db)
    third = owner(True)
    assert third.persistence.bindings.receipt(sibling) == untouched
    assert third.persistence.bindings.receipt(sid).policy == original_policy
    _, source, route, entry, _ = prepare_local_session(third, sid)
    assert source.profile == 'employee' and entry.session_id == sid and route.startswith('agent:employee:local:dm:')
    with closing(sqlite3.connect(db)) as con:
        assert con.execute('SELECT content FROM messages WHERE session_id=?', (sid,)).fetchone() == ('synthetic history',)
    async def resume():
        client = AuthorityConnection(third, object(), {'user_id': 'fixture-owner'})
        try:
            reply = await client.dispatch({'id': 1, 'method': 'session.resume', 'params': {'session_id': sid}})
            assert 'error' not in reply, reply.get('error')
            assert reply['result']['messages'][-1]['content'] == 'synthetic history'
        finally:
            await client.close()
    asyncio.run(resume())
    close_stores_under(profile)
    print('GREEN: RC1 session.resume returns original synthetic message; second run no-op, collision refused')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('payload', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='receipt-release-probe-') as tmp:
        probe(Path(tmp), args.payload.resolve(strict=True))
