"""
SQLAlchemy engine and session setup. Replaces the old raw-SQL `wp_db_handler.DBHandler`.

Connection settings come from the same `db_*` environment variables as before
(db_host, db_port, db_user, db_password, db_database).
"""

import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Iterator
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings
from sqlalchemy import Executable, create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

sys.modules['_mysql_connector'] = None  # Forces mysql-connector's pure Python fallback, as before


class DBConfig(BaseSettings):

    class Config:
        env_prefix = "db_"
        case_sensitive = False

    host: str
    user: str
    port: int
    password: str
    database: str

    @property
    def url(self) -> str:
        return (
            f"mysql+mysqlconnector://{quote_plus(self.user)}:{quote_plus(self.password)}"
            f"@{self.host}:{self.port}/{self.database}"
        )


@lru_cache
def get_engine() -> Engine:
    """One engine (and connection pool) per process, created on first use."""
    return create_engine(
        DBConfig().url,
        pool_pre_ping=True,   # drop connections RDS has closed while idle
        pool_recycle=3600,
    )


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    # expire_on_commit=False keeps loaded objects usable after commit, like the old dict rows.
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def SessionLocal() -> Session:
    """A new session for work outside a request (background tasks, queue processing)."""
    return _session_factory()()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, closed when the request finishes."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def one_at_a_time(session: Session, name: str, seconds: int = 20) -> Iterator[None]:
    """
    Makes anyone else asking for the same name, including the other copy of the API, wait until this is done.
    If it fails, whatever the session hadn't committed is undone.

    :raises TimeoutError: If someone else still has it after this many seconds.
    """
    name = name[:64]  # MySQL's longest lock name
    # The lock belongs to its connection, and the session changes connection each time it commits.
    with session.get_bind().engine.connect() as connection:
        if connection.scalar(select(func.get_lock(name, seconds))) != 1:
            raise TimeoutError(f"Still waiting for {name.split('-')[0]} after {seconds} seconds")
        try:
            session.rollback()  # so we see what was saved while we waited
            yield
        except Exception:
            session.rollback()
            raise
        finally:
            connection.scalar(select(func.release_lock(name)))


def to_utc_naive(value: datetime) -> datetime:
    """
    DATETIME columns hold naive UTC. Convert an aware datetime to naive UTC before binding it;
    a naive one is passed through unchanged. (The old raw SQL put the offset in the string and
    let MySQL convert it; a bound parameter would silently drop it instead.)
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def fetch_all(session: Session, stmt: Executable) -> list[dict[str, Any]]:
    """Run a select and return rows as plain, mutable dicts keyed by column label."""
    return [dict(row) for row in session.execute(stmt).mappings().all()]


def fetch_one(session: Session, stmt: Executable) -> dict[str, Any] | None:
    """Run a select and return the first row as a dict, or None."""
    row = session.execute(stmt).mappings().first()
    return dict(row) if row is not None else None
