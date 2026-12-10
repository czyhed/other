"""Postgres owns desired state. A row lock serializes changes to the local projection."""
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (Boolean, CheckConstraint, Column, ForeignKey, Integer, MetaData, String,
                        Table, Text, URL, Uuid, delete, insert, select, update)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from .packages import PackageError, Packages, check_name

schema = MetaData()
workspaces = Table('workspaces', schema,
    Column('slot', Integer, CheckConstraint('slot = 1'), primary_key=True, autoincrement=False),
    Column('id', Uuid, nullable=False, unique=True), Column('profile', String, nullable=False),
    Column('cwd', Text, nullable=False))
assignments = Table('assignments', schema,
    Column('workspace_id', Uuid, ForeignKey('workspaces.id'), primary_key=True),
    Column('name', String(64), primary_key=True), Column('description', Text, nullable=False),
    Column('enabled', Boolean, nullable=False))


@dataclass(frozen=True)
class Store:
    engine: AsyncEngine
    cwd: Path
    packages: Packages
    profile: str = 'validation'

    @classmethod
    def configured(cls):
        root = Path(os.environ['WORKBENCH_ROOT'])
        if not root.is_absolute() or '..' in root.parts or root == Path('/'):
            raise ValueError('WORKBENCH_ROOT must be an absolute dedicated host directory')
        url = URL.create('postgresql+asyncpg', username='workbench', password=os.environ['WORKBENCH_DB_PASSWORD'],
                         host='db', database='workbench')
        return cls(create_async_engine(url, pool_pre_ping=True), root / 'files',
                   Packages(Path('/edition/bundle'), Path('/edition/skills')))

    async def workspace(self, conn, *, lock=False):
        query = select(workspaces).where(workspaces.c.slot == 1)
        row = (await conn.execute(query.with_for_update() if lock else query)).one()
        if (row.profile, row.cwd) != (self.profile, str(self.cwd)):
            raise ValueError('Database belongs to a different edition binding; use its original root or a fresh volume')
        return row

    async def initialize(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(schema.create_all)
            await conn.execute(pg_insert(workspaces).values(slot=1, id=uuid4(), profile=self.profile,
                               cwd=str(self.cwd)).on_conflict_do_nothing(index_elements=['slot']))
            await self.workspace(conn)
        await self.reconcile()

    async def reconcile(self):
        async with self.engine.begin() as conn:
            workspace = await self.workspace(conn, lock=True)
            rows = await conn.execute(select(assignments).where(assignments.c.workspace_id == workspace.id))
            for row in rows:
                if row.enabled:
                    self.packages.validate(row.name)
                    self.packages.enable(row.name)
                else:
                    self.packages.disable(row.name)
                    await conn.execute(delete(assignments).where(assignments.c.workspace_id == workspace.id,
                                                                 assignments.c.name == row.name))

    async def change(self, name: str, *, enable: bool):
        check_name(name)
        async with self.engine.begin() as conn:
            workspace = await self.workspace(conn, lock=True)
            key = (assignments.c.workspace_id == workspace.id) & (assignments.c.name == name)
            existing = (await conn.execute(select(assignments).where(key))).one_or_none()
            if enable:
                desc = self.packages.validate(name)
                occupied = os.path.lexists(self.packages.skills / name)
                if occupied and (existing is None or not self.packages.linked(name)):
                    raise PackageError('Projection path occupied; refusing to adopt or replace it')
                if existing is None:
                    await conn.execute(insert(assignments).values(workspace_id=workspace.id, name=name,
                                                                  description=desc, enabled=True))
                else:
                    await conn.execute(update(assignments).where(key).values(description=desc, enabled=True))
            elif existing is not None:
                await conn.execute(update(assignments).where(key).values(enabled=False))
        # Commit intent first. A crash on either side of the filesystem operation is replayable.
        await self.reconcile()

    async def snapshot(self):
        async with self.engine.connect() as conn:
            workspace = await self.workspace(conn)
            query = select(assignments).where(assignments.c.workspace_id == workspace.id,
                                              assignments.c.enabled).order_by(assignments.c.name)
            skills = []
            for row in await conn.execute(query):
                if not self.packages.linked(row.name):
                    raise PackageError('Skill projection incomplete; retry the local assignment command')
                skills.append(dict(name=row.name, description=row.description, href=f'/skills/{row.name}/SKILL.md'))
            return dict(id=workspace.id, profile=workspace.profile, cwd=workspace.cwd, skills=skills)

    async def document(self, name: str):
        check_name(name)
        async with self.engine.connect() as conn:
            workspace = await self.workspace(conn)
            key = (assignments.c.workspace_id == workspace.id) & (assignments.c.name == name) & assignments.c.enabled
            if (await conn.execute(select(assignments.c.name).where(key))).scalar_one_or_none() is None:
                return None
            if not self.packages.linked(name):
                raise PackageError('Skill projection incomplete')
            return self.packages.document(name)
