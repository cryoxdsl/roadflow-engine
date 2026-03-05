from __future__ import annotations

import os
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def _database_url() -> str:
    return (
        os.getenv("ROADFLOW_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "sqlite+pysqlite:///./roadflow.db"
    )


def _create_engine():
    url = _database_url()
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
    elif url.startswith("postgresql"):
        # PostGIS tiger extension ships a tiger.edges table; force public first to avoid name collisions.
        connect_args = {"options": "-csearch_path=public"}
    else:
        connect_args = {}
    return create_engine(url, future=True, connect_args=connect_args)


engine = _create_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db() -> None:
    from api.app.models import Base

    Base.metadata.create_all(bind=engine)


def reset_db() -> None:
    from api.app.models import Base

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
