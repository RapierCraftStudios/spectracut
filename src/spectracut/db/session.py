# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database URL, engine, migrations and the per-request session."""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine
from sqlmodel import Session, create_engine

from spectracut.db.legacy import default_db_url, setting

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def database_url() -> str:
    """The database URL from SPECTRACUT_DB_URL (or its pre-merge name); makes a SQLite dir."""
    url = setting("DB_URL") or default_db_url()
    prefix = "sqlite:///"
    if url.startswith(prefix) and url != prefix + ":memory:":
        Path(url.removeprefix(prefix)).parent.mkdir(parents=True, exist_ok=True)
    return url


@cache
def _engine_for(url: str) -> Engine:
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args)


def get_engine() -> Engine:
    return _engine_for(database_url())


def alembic_config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url or database_url())
    return cfg


def migrate() -> None:
    """Apply every Alembic migration up to head."""
    command.upgrade(alembic_config(), "head")


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
