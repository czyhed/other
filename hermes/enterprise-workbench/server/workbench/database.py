"""The production transaction boundary. Creating an engine opens no connections."""
from contextlib import contextmanager
import os

from sqlalchemy import URL, create_engine, text


class Database:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def transaction(self):
        with self.engine.begin() as conn:
            def execute(statement, **params):
                return conn.execute(text(statement), params).mappings()
            yield execute

    @classmethod
    def from_env(cls):
        url = URL.create("postgresql+psycopg", os.environ["POSTGRES_USER"],
                         os.environ["POSTGRES_PASSWORD"], host=os.environ["POSTGRES_HOST"],
                         database=os.environ["POSTGRES_DB"])
        return cls(create_engine(url, pool_pre_ping=True, hide_parameters=True))
