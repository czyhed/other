import base64
import hashlib
from pathlib import Path
import re
import secrets
import time
from uuid import uuid4

from .config import identity

FLOW_TTL = 300
GRANT_TTL = 60
SESSION_TTL = 8 * 3600
MAX_SKILLS = 32
MAX_SKILL_BYTES = 64 * 1024


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode().rstrip('=')


def slug(name):
    if (len(name) > 64 or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name)
            or re.fullmatch(r'con|prn|aux|nul|(?:com|lpt)[1-9]', name)):
        raise ValueError('invalid skill name')
    return name


def first(rows):
    return next(iter(rows), None)


class Store:
    def __init__(self, database, clock=time.time):
        self.db = database
        self.clock = clock

    def check_realm(self, settings, *, initialize=False):
        with self.db.transaction() as sql:
            if initialize:
                for statement in Path(__file__).with_name('schema.sql').read_text().split(';'):
                    if statement.strip():
                        sql(statement)
                sql('INSERT INTO realm VALUES (1,:app,:corp) ON CONFLICT DO NOTHING',
                    app=settings.app_id, corp=settings.corp_id)
            row = first(sql('SELECT app_id,corp_id FROM realm WHERE singleton=1'))
            if not row or (row['app_id'], row['corp_id']) != (settings.app_id, settings.corp_id):
                raise ValueError('database belongs to a different app or tenant')

    def enroll(self, union_id, name):
        with self.db.transaction() as sql:
            row = first(sql('''INSERT INTO employee VALUES (:workspace,:uid,:name)
                ON CONFLICT (union_id) DO UPDATE SET display_name=excluded.display_name
                RETURNING workspace_id''', workspace=str(uuid4()), uid=identity(union_id), name=identity(name)))
            return row['workspace_id']

    def remove_employee(self, union_id):
        with self.db.transaction() as sql:
            sql('DELETE FROM employee WHERE union_id=:uid', uid=identity(union_id))

    def assign(self, workspace, name, content):
        slug(name)
        if (not content.strip() or len(content.encode()) > MAX_SKILL_BYTES
                or any(not c.isprintable() and not c.isspace() for c in content)
                or any(ord(c) < 32 and c not in '\r\n\t' for c in content)):
            raise ValueError('invalid skill text')
        with self.db.transaction() as sql:
            # Serialize changes to the workspace quota on both supported databases.
            row = first(sql('UPDATE employee SET display_name=display_name WHERE workspace_id=:w RETURNING workspace_id', w=workspace))
            if row is None:
                raise ValueError('unknown workspace')
            names = {r['name'] for r in sql('SELECT name FROM assigned_skill WHERE workspace_id=:w', w=workspace)}
            if name not in names and len(names) >= MAX_SKILLS:
                raise ValueError('skill quota reached')
            sql('''INSERT INTO assigned_skill VALUES (:w,:name,:content) ON CONFLICT (workspace_id,name)
                DO UPDATE SET content=excluded.content''', w=workspace, name=name, content=content)

    def revoke(self, workspace, name):
        with self.db.transaction() as sql:
            sql('DELETE FROM assigned_skill WHERE workspace_id=:w AND name=:name', w=workspace, name=slug(name))

    def prune(self):
        now = int(self.clock())
        with self.db.transaction() as sql:
            for table in ('upstream_code', 'login_flow', 'login_grant', 'desktop_session'):
                sql(f'DELETE FROM {table} WHERE expires<=:now', now=now)

    def start(self, pkce, port, desktop_state):
        state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.prune()
        with self.db.transaction() as sql:
            sql('INSERT INTO login_flow VALUES (:s,:b,:pkce,:port,:state,:exp)',
                s=digest(state), b=digest(browser), pkce=pkce, port=port, state=desktop_state,
                exp=int(self.clock()) + FLOW_TTL)
        return state, browser

    def take_flow(self, state, browser, upstream):
        now = int(self.clock())
        with self.db.transaction() as sql:
            row = first(sql('''DELETE FROM login_flow WHERE digest=:s AND browser=:b AND expires>:now
                RETURNING challenge,port,desktop_state''', s=digest(state), b=digest(browser), now=now))
            if row is None or upstream is None:
                return None
            claimed = first(sql('''INSERT INTO upstream_code VALUES (:d,:exp) ON CONFLICT DO NOTHING
                RETURNING digest''', d=digest(upstream), exp=now + 600))
            return dict(row) if claimed is not None else None

    def grant(self, union_id, pkce):
        code = secrets.token_urlsafe(32)
        with self.db.transaction() as sql:
            row = first(sql('''INSERT INTO login_grant (digest,workspace_id,challenge,expires)
                SELECT :d,workspace_id,:challenge,:exp FROM employee WHERE union_id=:uid RETURNING digest''',
                d=digest(code), challenge=pkce, exp=int(self.clock()) + GRANT_TTL, uid=union_id))
            return code if row is not None else None

    def exchange(self, code, verifier):
        token = secrets.token_urlsafe(32)
        now = int(self.clock())
        with self.db.transaction() as sql:
            row = first(sql('''DELETE FROM login_grant WHERE digest=:d AND challenge=:pkce AND expires>:now
                RETURNING workspace_id''', d=digest(code), pkce=challenge(verifier), now=now))
            if row is None:
                return None
            sql('INSERT INTO desktop_session VALUES (:d,:w,:exp)', d=digest(token), w=row['workspace_id'], exp=now + SESSION_TTL)
        return token

    def me(self, token):
        with self.db.transaction() as sql:
            rows = iter(sql('''SELECT e.workspace_id,e.display_name,a.name,a.content FROM desktop_session s
                JOIN employee e ON e.workspace_id=s.workspace_id LEFT JOIN assigned_skill a ON a.workspace_id=e.workspace_id
                WHERE s.digest=:d AND s.expires>:now ORDER BY a.name''', d=digest(token), now=int(self.clock())))
            row = next(rows, None)
            if row is None:
                return None
            skills = [] if row['name'] is None else [{'name': row['name'], 'content': row['content']}]
            skills.extend({'name': r['name'], 'content': r['content']} for r in rows)
            return dict(workspace_id=row['workspace_id'], display_name=row['display_name'], skills=skills)

    def issue_inference(self, desktop):
        token = secrets.token_urlsafe(32)
        now = int(self.clock())
        with self.db.transaction() as sql:
            row = first(sql('''SELECT workspace_id,expires FROM desktop_session
                WHERE digest=:p AND expires>:now''', p=digest(desktop), now=now))
            if row is None:
                return None
            ttl = min(SESSION_TTL, row['expires'] - now)
            sql('INSERT INTO model_session VALUES (:d,:p,:exp)', d=digest(token), p=digest(desktop), exp=now+ttl)
            return dict(access_token=token, workspace_id=row['workspace_id'], expires_in=ttl)

    def inference_workspace(self, token):
        with self.db.transaction() as sql:
            row = first(sql('''SELECT e.workspace_id FROM model_session m
                JOIN desktop_session s ON s.digest=m.parent JOIN employee e ON e.workspace_id=s.workspace_id
                WHERE m.digest=:d AND m.expires>:now AND s.expires>:now''', d=digest(token), now=int(self.clock())))
            return row['workspace_id'] if row else None

    def logout(self, token):
        with self.db.transaction() as sql:
            return first(sql('DELETE FROM desktop_session WHERE digest=:d AND expires>:now RETURNING digest',
                             d=digest(token), now=int(self.clock()))) is not None
